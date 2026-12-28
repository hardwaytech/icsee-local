"""The cameras' own protocol, on their TCP port 34567 (known as DVRIP, or Sofia).

A packet is a header of 20 bytes and a body. The header holds a fixed first byte, the session
number the camera gave at the login, a counter, the number of the message and the length of the
body. A body is JSON, except for pictures and video. The answer to message N is message N + 1.

    1000  login. The password is never sent: a digest of it is (password_digest)
    1006  keep-alive, for as long as a connection is held
    1020  what the camera is: SystemInfo
    1042  read a setting; the one that is read is the address of the server the camera talks to while
          it sleeps (heartbeat.py)
    1410  start a video stream; 1412 carries it; 1413 asks for it first
    1500  subscribe to alarms; 1504 is an alarm, sent by the camera when it has one
    1560  take a picture; the answer is a JPEG
    1610  report the battery from now on; the camera then sends it by itself, as message 2024

Everything here asks. Nothing in this file changes a setting of a camera.

This module does not import Home Assistant.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import struct
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

_LOGGER = logging.getLogger(__name__)

PORT = 34567

HEADER = struct.Struct("<BB2xII2xHI")
MAGIC = 0xFF
MAX_BODY = 1 << 21

LOGIN = 1000
KEEP_ALIVE = 1006
SYSTEM_INFO = 1020
READ_SETTING = 1042
VIDEO_START = 1410
VIDEO_DATA = 1412
VIDEO_CLAIM = 1413
ALARM_SUBSCRIBE = 1500
ALARM = 1504
PICTURE = 1560
REPORT = 1610

OK = (100, 515)
REFUSED = (106, 203, 204, 205, 206)       # wrong user or password, or the account is locked

JPEG = b"\xff\xd8"                        # how one begins

BATTERY = "Dev.ElectCapacity"
BATTERY_REPORT = 5                        # which of the camera's reports is the battery's

HEARTBEAT = "NetWork.HeartBeatServCfg"

ANSWER_TIMEOUT = 4.0
SLOW_TIMEOUT = 8.0                        # the same, while a picture is still on its way: what follows waits for it
KEEP_ALIVE_EVERY = 8.0                    # the camera asks for one every 30 s
SILENCE = 25.0                            # a camera that sent nothing for this long is gone

STREAMS = {"low": "Extra1", "high": "Main"}

_DIGITS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


class ProtocolError(Exception):
    """The camera did not answer, hung up, or sent something that is not its protocol."""


class LoginRefused(ProtocolError):
    """The camera does not take this user and password. Never send them again: a camera locks
    its account after a few wrong logins in a row."""


def password_digest(password: str) -> str:
    """What a login carries instead of the password: its MD5, each pair of bytes folded into
    one letter or digit."""
    digest = hashlib.md5(password.encode()).digest()
    return "".join(_DIGITS[(a + b) % 62] for a, b in zip(digest[::2], digest[1::2], strict=True))


def pack(message: int, data: dict | None, session: int = 0, number: int = 0) -> bytes:
    body = b"" if data is None else json.dumps(data).encode() + b"\n\x00"
    return HEADER.pack(MAGIC, 0, session, number, message, len(body)) + body


def unpack(body: bytes) -> dict:
    """The JSON of a body, or {} when it holds none."""
    try:
        data = json.loads(body.rstrip(b"\x00\n").decode("utf-8", "replace"))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


async def read_packet(reader: asyncio.StreamReader) -> tuple[int, bytes]:
    """The next packet, as (message, body)."""
    header = await reader.readexactly(HEADER.size)
    magic, _, _session, _number, message, length = HEADER.unpack(header)
    if magic != MAGIC or length > MAX_BODY:
        raise ProtocolError("it answered with something that is not the protocol of these cameras")
    return message, await reader.readexactly(length) if length else b""


@dataclass(frozen=True)
class About:
    """What a camera says it is."""
    serial: str
    model: str | None = None
    firmware: str | None = None


UNKNOWN_PERCENT = 15       # what a camera says when it does not know (see battery_of)


@dataclass(frozen=True)
class Battery:
    percent: int
    charging: bool


def battery_of(data: dict) -> Battery | None:
    """The battery in a report, or None when the camera itself does not know it.

    `electable` is 0 (not charging), 1 (charging), 2 (full) or 3 (unknown). With 3 the other
    values are not to be trusted: the camera that sends it says 15 % one minute and 100 % the next.
    It says that 15 % with other values of `electable` too, so 15 is never believed. A battery that
    really has 15 % shows what was read before, until it has 14 or 16."""
    told = data.get(BATTERY)
    if not isinstance(told, dict):
        return None
    percent, charging = told.get("percent"), told.get("electable")
    if charging not in (0, 1, 2) or isinstance(percent, bool) or not isinstance(percent, (int, float)):
        return None
    return Battery(int(percent), charging == 1) if 0 <= percent <= 100 and percent != UNKNOWN_PERCENT else None


# ---------------------------------------------------------------- video

@dataclass(frozen=True, slots=True)
class Frame:
    """One picture of a video, or a bit of its sound."""
    kind: str                             # "video" or "audio"
    codec: str                            # H264, H265; PCMA, PCMU
    rate: int                             # pictures a second (0 when it is not said), or samples a second
    data: bytes = field(repr=False)       # video: Annex B, every part after a start code
    key: bool = False                     # a picture that needs none before it


_VIDEO = {2: "H264", 3: "H265"}
_AUDIO = {10: "PCMU", 14: "PCMA"}
_RATES = (4000, 8000, 11025, 16000, 20000, 22050, 32000, 44100, 48000)
_KEY = b"\x00\x00\x01\xfc"


class FrameReader:
    """Puts a stream back together: the camera cuts it into packets with no regard for where a
    frame ends, and every frame starts with 00 00 01 and what it is.

        FC, FE  a key picture: codec, pictures a second (the lower five bits), size, time, length
                (16 bytes in all)
        FD      a picture that builds on the ones before: length (8 bytes)
        FA      sound: codec, sample rate, length (8 bytes)
        F9      something else: length (8 bytes); not used
    """

    def __init__(self) -> None:
        self._buffer = bytearray()
        self._codec: str | None = None

    def feed(self, data: bytes) -> Iterator[Frame]:
        buffer = self._buffer
        buffer += data
        while len(buffer) >= 16:
            kind = buffer[3]
            if buffer[:3] != b"\x00\x00\x01" or kind not in (0xFC, 0xFE, 0xFD, 0xFA, 0xF9):
                self._find_key()
                if len(buffer) < 16:
                    return
                continue
            if kind in (0xFC, 0xFE):
                head, length = 16, int.from_bytes(buffer[12:16], "little")
            elif kind == 0xFD:
                head, length = 8, int.from_bytes(buffer[4:8], "little")
            else:
                head, length = 8, int.from_bytes(buffer[6:8], "little")
            if length > MAX_BODY:
                del buffer[:4]                       # it only looked like the start of a frame
                self._find_key()
                continue
            if len(buffer) < head + length:
                return
            body, codec, rate = bytes(buffer[head:head + length]), buffer[4], buffer[5]
            del buffer[:head + length]
            if kind in (0xFC, 0xFE):
                self._codec = _VIDEO.get(codec & 0x0F)
                if self._codec:
                    yield Frame("video", self._codec, rate & 0x1F, body, key=True)
            elif kind == 0xFD:
                if self._codec:
                    yield Frame("video", self._codec, 0, body)
            elif kind == 0xFA and codec in _AUDIO and 1 <= rate <= len(_RATES):
                yield Frame("audio", _AUDIO[codec], _RATES[rate - 1], body)

    def _find_key(self) -> None:
        """Out of step: drop everything up to the next key picture."""
        at = self._buffer.find(_KEY)
        del self._buffer[:at if at >= 0 else max(0, len(self._buffer) - 3)]


# ---------------------------------------------------------------- a connection

class Session:
    """One connection to a camera that is awake, from the login until it is closed.

    A camera stays awake for as long as a connection is held, and goes back to sleep within
    seconds of the last one being closed. Close it: every second costs battery.

    on_alarm(event)       the camera reported this alarm (its start; the end is not told)
    on_battery(battery)   the camera reported its battery; only after report_battery()
    on_frame(frame)       a frame of the video; only after start_video()
    on_picture(jpeg)      a picture came after picture() had stopped waiting for it: over a weak Wi-Fi
                          link one takes seconds
    """

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, *,
                 on_alarm: Callable[[str], None] | None = None,
                 on_battery: Callable[[Battery], None] | None = None,
                 on_frame: Callable[[Frame], None] | None = None,
                 on_picture: Callable[[bytes], None] | None = None) -> None:
        self._reader, self._writer = reader, writer
        self._on_alarm, self._on_battery, self._on_frame = on_alarm, on_battery, on_frame
        self._on_picture = on_picture
        self.owes_picture = False                     # it was asked for one, and has not answered yet
        self._session = self._number = 0
        self._asking = asyncio.Lock()                 # one request at a time, each after the last one's answer
        self._awaited: tuple[tuple[int, ...], asyncio.Future] | None = None
        self._frames = FrameReader()
        self._heard = asyncio.get_running_loop().time()
        self._tasks: list[asyncio.Task] = []
        self._ended = asyncio.Event()

    @property
    def alive(self) -> bool:
        return bool(self._tasks) and not self._ended.is_set()

    async def ended(self) -> None:
        """Wait until the connection is over, whoever ended it."""
        await self._ended.wait()

    # ------------------------------------------------------------ what the camera sends

    async def _read(self) -> None:
        loop = asyncio.get_running_loop()
        try:
            while True:
                message, body = await read_packet(self._reader)
                self._heard = loop.time()
                if message == VIDEO_DATA:
                    if self._on_frame:
                        for frame in self._frames.feed(body):
                            self._on_frame(frame)
                elif message == ALARM:
                    alarm = unpack(body).get("AlarmInfo")
                    if isinstance(alarm, dict) and alarm.get("Status") == "Start" and self._on_alarm:
                        self._on_alarm(str(alarm.get("Event")))
                elif self._awaited and message in self._awaited[0]:
                    if not self._awaited[1].done():
                        self._awaited[1].set_result(body)
                elif message == PICTURE + 1:
                    self.owes_picture = False
                    if self._on_picture and body.startswith(JPEG):
                        self._on_picture(body)
                elif self._on_battery and BATTERY.encode() in body[:200]:
                    battery = battery_of(unpack(body))
                    if battery:
                        self._on_battery(battery)
        except (asyncio.IncompleteReadError, OSError, ProtocolError) as error:
            _LOGGER.debug("A connection ended: %s", type(error).__name__)
        finally:
            self._end()

    async def _keep(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            await asyncio.sleep(KEEP_ALIVE_EVERY)
            if self._ended.is_set():
                return
            if loop.time() - self._heard > SILENCE:
                self._end()
                return
            self._send(KEEP_ALIVE, {"Name": "KeepAlive"})

    def _end(self) -> None:
        if self._awaited and not self._awaited[1].done():
            self._awaited[1].set_exception(ProtocolError("it closed the connection"))
        self._ended.set()
        self._writer.close()

    async def close(self) -> None:
        for task in self._tasks:
            task.cancel()
        self._end()
        with contextlib.suppress(OSError, asyncio.TimeoutError):
            await asyncio.wait_for(self._writer.wait_closed(), 1.0)

    # ------------------------------------------------------------ what it is asked

    def _send(self, message: int, data: dict) -> None:
        if self._ended.is_set():
            raise ProtocolError("the connection is closed")
        if self._session:
            data = {**data, "SessionID": f"0x{self._session:08X}"}
        self._writer.write(pack(message, data, self._session, self._number))
        self._number += 1

    async def ask(self, message: int, data: dict, answers: tuple[int, ...] = (),
                  timeout: float | None = None) -> bytes:
        """Send a request and wait for the body of its answer."""
        async with self._asking:
            answer = asyncio.get_running_loop().create_future()
            self._awaited = (answers or (message + 1,), answer)
            try:
                self._send(message, data)
                return await asyncio.wait_for(
                    answer, timeout or (SLOW_TIMEOUT if self.owes_picture else ANSWER_TIMEOUT))
            except asyncio.TimeoutError:
                raise ProtocolError("it did not answer in time") from None
            finally:
                self._awaited = None

    async def login(self, user: str, password: str) -> None:
        """Once per connection. Raises LoginRefused, or ProtocolError for any other failure."""
        self._tasks = [asyncio.create_task(self._read()), asyncio.create_task(self._keep())]
        answer = unpack(await self.ask(LOGIN, {
            "EncryptType": "MD5", "LoginType": "DVRIP-Web", "UserName": user, "PassWord": password_digest(password)}))
        result = answer.get("Ret")
        if result in REFUSED:
            raise LoginRefused(f"it refused the user and password (code {result})")
        if result not in OK:
            raise ProtocolError(f"it answered the login with code {result}")
        try:
            self._session = int(str(answer.get("SessionID")), 16)
        except ValueError:
            raise ProtocolError("it answered the login without a session") from None

    async def about(self) -> About:
        told = unpack(await self.ask(SYSTEM_INFO, {"Name": "SystemInfo"})).get("SystemInfo")
        serial = told.get("SerialNo") if isinstance(told, dict) else None
        if not serial:
            raise ProtocolError("it did not say its serial number")
        return About(str(serial).strip().lower(), told.get("DeviceModel") or told.get("HardWare") or None,
                     told.get("SoftWareVersion") or None)

    async def subscribe(self) -> None:
        """Have the camera send its alarms over this connection."""
        await self.ask(ALARM_SUBSCRIBE, {"Name": ""})

    async def report_battery(self) -> None:
        """Have the camera report its battery, now and when it changes. The setting of the same
        name could simply be read, but what it holds is often wrong (see battery_of)."""
        answer = await self.ask(REPORT, {"Name": "OPTUpData", "OPTUpData": {"UpLoadDataType": BATTERY_REPORT}})
        if self._on_battery and (battery := battery_of(unpack(answer))):     # it is in the answer itself
            self._on_battery(battery)

    async def heartbeat_address(self) -> str | None:
        """The server of the maker the camera keeps a connection to while it sleeps. It is another
        one after most wake-ups."""
        told = unpack(await self.ask(READ_SETTING, {"Name": HEARTBEAT})).get(HEARTBEAT)
        address = told.get("HeartBeatServIp") if isinstance(told, dict) else None
        return address if isinstance(address, str) else None

    async def picture(self, timeout: float | None = None) -> bytes | None:
        """A picture the camera takes now, as a JPEG. None when it sends something else. One that takes
        longer than `timeout` is not lost: it goes to on_picture()."""
        try:
            body = await self.ask(PICTURE, {"Name": "OPSNAP", "OPSNAP": {"Channel": 0}}, timeout=timeout)
        except ProtocolError:
            self.owes_picture = True
            raise
        return body if body.startswith(JPEG) else None

    async def start_video(self, stream: str) -> None:
        """Start "low" or "high". One stream per connection."""
        def monitor(action: str) -> dict:
            return {"Name": "OPMonitor", "OPMonitor": {"Action": action, "Parameter": {
                "Channel": 0, "CombinMode": "NONE", "StreamType": STREAMS[stream], "TransMode": "TCP"}}}

        # The answer to the claim is not looked at: a camera that answers it with an error (103)
        # sends the video all the same.
        await self.ask(VIDEO_CLAIM, monitor("Claim"))
        self._send(VIDEO_START, monitor("Start"))


async def connect(host: str, timeout: float, port: int | None = None) -> tuple | None:
    """A connection to the camera's port as (reader, writer), or None: a sleeping camera does not
    answer at all."""
    try:
        return await asyncio.wait_for(asyncio.open_connection(host, port or PORT, limit=1 << 20), timeout)
    except (OSError, asyncio.TimeoutError):
        return None
