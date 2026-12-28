"""Waking a camera, over the connection it keeps while it sleeps.

Asleep, a camera answers nothing, but its network chip holds one TCP connection to a server of the
maker, on port 6612, and the iCSee app wakes the camera through it. When the router sends that
connection to Home Assistant instead, this server is at its other end, and can wake the camera too.
It is optional: nothing else of the integration needs it, and it does not matter how the router
does it (README.md, "Waking a camera").

A message is 4 letters, the length of its body (2 bytes), 6 more bytes, and the body, which begins
with the camera's serial number (16 bytes) in every message but the last one here. Some are filled
up with zeros (SIZES).

    M1GQ  from the camera, first on every connection: its serial number twice, and a key of 16
          bytes that it makes anew each time
    M1GP  the answer: every how many seconds to report (120), "Success OK"
    M1RQ  from the camera: the address of another server of the maker it is connected to
    M1RP  the answer: "Success OK"
    M1HB  from the camera, at that interval and whenever it wakes or falls asleep: which of the two
          it is, in the last 2 of the 6 bytes. It is not answered
    M1WQ  to the camera: wake up. The body is the key it gave on this connection

So the app keeps working, everything the camera says is passed on to the server of the maker it
meant to talk to, and what that server says is passed on to the camera. The camera itself is
answered here, at once, and so it can be woken from here also when the maker cannot be reached.
Which server it meant is in none of the messages and is lost on the way here: the camera keeps the
address among its settings, where watcher.py reads it while the camera is awake.

Every connection and every request to wake a camera is logged, at the level "info": from which
address, and the maker's server. What a camera reports every 2 minutes is not. A serial number or a
key is never in a log line.

This module does not import Home Assistant.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging
import struct
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from .dvrip import ProtocolError

_LOGGER = logging.getLogger(__name__)

PORT = 6612

HEADER = struct.Struct("<4sH6s")
MAX_BODY = 4096
SERIAL = 16                            # bytes a serial number takes, filled up with zeros
KEY = slice(2 * SERIAL, 3 * SERIAL)    # where the key is in the body of M1GQ

HELLO, HELLO_ANSWER = b"M1GQ", b"M1GP"
REGISTER, REGISTER_ANSWER = b"M1RQ", b"M1RP"
BEAT, WAKE = b"M1HB", b"M1WQ"
SIZES = {HELLO_ANSWER: 52, BEAT: 64, WAKE: 64}       # what these are filled up to
PLAIN = b"000000"
DONE = b"Success OK"

BEAT_EVERY = 120                       # seconds; what the maker's server tells the cameras
SILENCE = 2.5 * BEAT_EVERY             # a camera that said nothing for this long is gone
HELLO_TIMEOUT = 10.0                   # how long a new connection has to say which camera it is
GONE_AFTER = 15.0                      # a camera that wakes closes its connection and opens a new one
WAKE_ANSWER = 3.0                      # a camera that is told to wake says that it does after 0.4 s
WAKE_TRIES = 2
MAKER_TIMEOUT = 10.0
RETRY, RETRY_MOST = 5.0, 300.0         # until the maker's server is tried again, doubled every time


@dataclass(frozen=True)
class Message:
    tag: bytes
    code: bytes
    body: bytes
    raw: bytes                         # all of it, as it is sent on

    @property
    def serial(self) -> str:
        return self.body[:SERIAL].rstrip(b"\x00").decode("latin-1").lower()


def pack(tag: bytes, body: bytes, code: bytes = PLAIN) -> bytes:
    return (HEADER.pack(tag, len(body), code) + body).ljust(SIZES.get(tag, 0), b"\x00")


class Reader:
    """Cuts what arrives into messages."""

    def __init__(self) -> None:
        self._buffer = bytearray()

    def feed(self, data: bytes) -> Iterator[Message]:
        buffer = self._buffer
        buffer += data
        while True:
            del buffer[:len(buffer) - len(buffer.lstrip(b"\x00"))]       # what filled up the one before
            if buffer[:2] != b"M1"[:len(buffer)]:
                raise ProtocolError("it is not the protocol of these cameras")
            if len(buffer) < HEADER.size:
                return
            tag, length, code = HEADER.unpack_from(buffer)
            if length > MAX_BODY:
                raise ProtocolError("a message is too long")
            end = HEADER.size + length
            if len(buffer) < end:
                return
            raw = bytes(buffer[:end])
            del buffer[:end]
            yield Message(tag, code, raw[HEADER.size:], raw.ljust(SIZES.get(tag, 0), b"\x00"))


def address_of(writer: asyncio.StreamWriter) -> str:
    return (writer.get_extra_info("peername") or ("an unknown address",))[0]


def usable(address: str | None) -> bool:
    """Whether the camera's messages may be passed on to this address: one on the internet, never
    one in the house."""
    try:
        known = ipaddress.IPv4Address(address or "")
    except ValueError:
        return False
    return known.is_global and not known.is_multicast


class Line:
    """The connection of one camera, from when it is expected on.

    on_change()          it can be woken now, or cannot any more
    on_address(address)  the camera talks to another server of the maker now
    """

    def __init__(self, serial: str, name: str, address: str | None = None) -> None:
        self.serial, self.name = serial.lower(), name
        self.on_change: Callable[[], None] = lambda: None
        self.on_address: Callable[[str], None] = lambda _address: None
        self.maker_port = PORT
        self.state: bool | None = None                # as the camera last said: awake or not, None: it did not
        self._address = address
        self._camera: asyncio.StreamWriter | None = None
        self._maker: asyncio.StreamWriter | None = None
        self._key = b""
        self._said: list[bytes] = []                  # what tells the maker's server who this is
        self._beat = b""
        self._stirred = asyncio.Event()
        self._told = float("-inf")                    # when it was last told to wake, by the loop's clock
        self._passing: asyncio.Task | None = None
        self._goodbye: asyncio.TimerHandle | None = None
        self._echo = False

    # ------------------------------------------------------------ waking it

    @property
    def asleep(self) -> bool:
        return self.state is False

    @property
    def ready(self) -> bool:
        """Whether the camera can be woken. It stays so for the moment in which a camera that wakes
        changes its connection."""
        return self._camera is not None or self._goodbye is not None

    async def wake(self) -> bool:
        """Wake the camera. False: it did not say that it does."""
        for _ in range(WAKE_TRIES):
            if self._camera is None:
                return self._goodbye is not None      # it changes its connection: it is waking already
            if not self._key:
                return False
            self._stirred.clear()
            _LOGGER.info("Home Assistant wakes camera %s", self.name)
            self._tell(pack(WAKE, self._key))
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._stirred.wait(), WAKE_ANSWER)
                return True
        return False

    def _tell(self, wake: bytes) -> None:
        if self.asleep:
            self._told = asyncio.get_running_loop().time()
        self._camera.write(wake)

    def was_told(self, seconds: float) -> bool:
        """Whether the camera was told to wake in the last seconds, by Home Assistant or by the app.
        Says so once: the next wake-up is another one."""
        told, self._told = self._told, float("-inf")
        return asyncio.get_running_loop().time() - told < seconds

    # ------------------------------------------------------------ the camera

    def take(self, writer: asyncio.StreamWriter, first: Message) -> bool:
        """The camera connected, and this is the first thing it said. False: it is not the camera,
        but what was passed on to the maker, sent back here by the router."""
        if self._camera is not None:
            if first.tag == HELLO and first.body[KEY] == self._key:
                if not self._echo:
                    _LOGGER.warning("What Home Assistant passes on to the maker's server for camera %s comes back to "
                                    "it. The router's rule has to redirect the camera's own traffic only. The iCSee "
                                    "app cannot wake the camera until that is changed and the camera has woken",
                                    self.name)
                self._echo = True
                self._stop_passing()
                return False
            self._camera.close()
        new = not self.ready
        self._leave()
        self._camera, self._key, self._said, self._beat, self._echo = writer, b"", [], b"", False
        self.state = None
        self._pass_on()
        _LOGGER.info("Camera %s connected from %s and can be woken. The maker's server it is passed on to: %s",
                     self.name, address_of(writer), self._address or "not known until the camera was awake")
        if new:
            self.on_change()
        return True

    def heard(self, writer: asyncio.StreamWriter, message: Message) -> None:
        if writer is not self._camera or message.serial != self.serial:
            return
        serial = message.body[:SERIAL]
        if message.tag == HELLO:
            key = message.body[KEY]
            self._key, self._said = key if len(key) == SERIAL else b"", [message.raw]
            writer.write(pack(HELLO_ANSWER, serial + struct.pack("<Q", BEAT_EVERY) + DONE + bytes(2)))
        elif message.tag == REGISTER:
            self._said = [*self._said[:1], *self._said[1:][-2:], message.raw]
            writer.write(pack(REGISTER_ANSWER, serial + bytes(4) + DONE + bytes(6)))
        elif message.tag == BEAT:
            self._beat, self.state = message.raw, message.code[4:] != b"\x00\x00"
            if self.state:
                self._stirred.set()
        if self._maker:
            self._maker.write(message.raw)

    def lost(self, writer: asyncio.StreamWriter) -> None:
        """This connection of the camera ended."""
        if writer is not self._camera:
            return
        self._camera, self.state = None, None
        self._stop_passing()
        self._goodbye = asyncio.get_running_loop().call_later(GONE_AFTER, self._gone)

    def _gone(self) -> None:
        self._goodbye = None
        _LOGGER.info("Camera %s is not connected any more and cannot be woken", self.name)
        self.on_change()

    def _leave(self) -> None:
        if self._goodbye:
            self._goodbye.cancel()
            self._goodbye = None

    # ------------------------------------------------------------ the maker's server

    def set_address(self, address: str | None) -> None:
        """The server of the maker the camera talks to now, as the camera has it in its settings."""
        if not usable(address) or address == self._address:
            return
        self._address = address
        _LOGGER.info("Camera %s uses the maker's server %s now", self.name, address)
        self.on_address(address)
        if self._camera is not None and not self._echo:
            self._pass_on()

    def _pass_on(self) -> None:
        self._stop_passing()
        if self._address:
            self._passing = asyncio.create_task(self._passes_on(self._address), name=f"icsee_local maker {self.name}")

    def _stop_passing(self) -> None:
        passing, self._passing = self._passing, None
        if passing:
            passing.cancel()

    async def _passes_on(self, address: str) -> None:
        """Keep a connection to the maker's server for as long as the camera has one to us."""
        now, pause = asyncio.get_running_loop().time, RETRY
        while True:
            began = now()
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(address, self.maker_port), MAKER_TIMEOUT)
            except (OSError, asyncio.TimeoutError) as error:
                _LOGGER.debug("Camera %s: the maker's server cannot be reached: %s", self.name, type(error).__name__)
            else:
                try:
                    await self._between(reader, writer)
                except (OSError, ProtocolError) as error:
                    _LOGGER.debug("Camera %s: the maker's server: %s", self.name, error)
                finally:
                    if self._maker is writer:
                        self._maker = None
                    writer.close()
            pause = RETRY if now() - began > RETRY_MOST else min(2 * pause, RETRY_MOST)
            await asyncio.sleep(pause)

    async def _between(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        messages = Reader()
        writer.write(b"".join(self._said[:1]))
        while data := await reader.read(4096):
            for message in messages.feed(data):
                if message.tag == HELLO_ANSWER and self._maker is not writer:
                    writer.write(b"".join(self._said[1:]) + self._beat)      # what the camera said meanwhile
                    self._maker = writer
                if message.tag in (HELLO_ANSWER, REGISTER_ANSWER) or self._camera is None:
                    continue                                     # the camera has its answer
                if message.tag == WAKE:
                    _LOGGER.info("The iCSee app wakes camera %s, through the maker's server %s", self.name,
                                 address_of(writer))
                    self._tell(message.raw)
                else:
                    self._camera.write(message.raw)

    async def close(self) -> None:
        passing = self._passing
        self._stop_passing()
        self._leave()
        camera, self._camera = self._camera, None
        if camera:
            camera.close()
        if passing:
            await asyncio.gather(passing, return_exceptions=True)


class Server:
    """Where the cameras connect to. It listens for as long as there is a camera to wait for."""

    def __init__(self, port: int | None = None) -> None:
        self.port = PORT if port is None else port
        self._lines: dict[str, Line] = {}
        self._server: asyncio.Server | None = None
        self._changing = asyncio.Lock()               # Home Assistant sets several cameras up at once
        self._open: set[asyncio.Task] = set()

    async def add(self, line: Line) -> None:
        """Expect this camera. Raises OSError when the port cannot be opened."""
        async with self._changing:
            if self._server is None:
                # On every address of this machine: the cameras are on the network, not on this machine.
                self._server = await asyncio.start_server(self._serve, "0.0.0.0", self.port)  # noqa: S104
                self.port = self._server.sockets[0].getsockname()[1]
            self._lines[line.serial] = line

    async def remove(self, line: Line) -> None:
        async with self._changing:
            if self._lines.get(line.serial) is line:
                del self._lines[line.serial]
            await line.close()
            if not self._lines:
                await self.stop()

    async def stop(self) -> None:
        server, self._server = self._server, None
        if server:
            server.close()
        await asyncio.gather(*(line.close() for line in self._lines.values()))
        self._lines.clear()
        tasks = list(self._open)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        self._open.add(task)
        messages, line = Reader(), None
        try:
            while data := await asyncio.wait_for(reader.read(4096), SILENCE if line else HELLO_TIMEOUT):
                for message in messages.feed(data):
                    if line is None:
                        if message.tag != HELLO or len(message.body) < KEY.stop:
                            _LOGGER.debug("Something that is no camera connected, and was let go")
                            return
                        known = self._lines.get(message.serial)
                        if known is None:
                            _LOGGER.info("A camera that is not set up to be woken connected from %s, and was let go. "
                                         "The iCSee app cannot wake it while the router sends its connection here",
                                         address_of(writer))
                            return
                        if not known.take(writer, message):
                            return
                        line = known
                    line.heard(writer, message)
        except (OSError, asyncio.TimeoutError, ProtocolError) as error:
            _LOGGER.debug("A connection on port %d ended: %s", self.port, type(error).__name__)
        finally:
            self._open.discard(task)
            if line:
                line.lost(writer)
            writer.close()
