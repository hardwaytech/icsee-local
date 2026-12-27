"""A small video server inside Home Assistant, for Home Assistant's own players only.

These cameras serve no video that a player understands: their RTSP port is closed, and the video
comes over their own protocol. This server speaks RTSP, which both of Home Assistant's players
open (its stream component and go2rtc), and gives them the camera's own pictures and sound. The
video is not converted, only repacked, so it costs next to nothing.

It listens on 127.0.0.1, on a port the system picks, and a stream's address holds a long random
word that is made anew at every start. A camera's password is in no address.

What is spoken: RTSP 1.0 with the media inside the same TCP connection (RFC 2326, 10.12), H.264
(RFC 6184), H.265 (RFC 7798) and G.711 (RFC 3551) in RTP packets.

This module does not import Home Assistant.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
import re
import secrets
import struct
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

from .dvrip import Frame
from .video import Viewer, parameters, unit_type, units

_LOGGER = logging.getLogger(__name__)

LOCALHOST = "127.0.0.1"
PAYLOAD = 1400                            # bytes of media in one RTP packet
VIDEO_CLOCK = 90000
FIRST = 1.0                               # what the time of the first frame is, in seconds
READY_TIMEOUT = 4.0                       # Home Assistant's players give up after 5 s
MAX_REQUEST = 16384
METHODS = "OPTIONS, DESCRIBE, SETUP, PLAY, GET_PARAMETER, SET_PARAMETER, TEARDOWN"

REASONS = {200: "OK", 400: "Bad Request", 404: "Not Found", 454: "Session Not Found",
           455: "Method Not Valid in This State", 461: "Unsupported Transport", 501: "Not Implemented"}


# ---------------------------------------------------------------- RTP

class Track:
    """The RTP packets of a stream's video or sound."""

    def __init__(self, frame: Frame) -> None:
        self.codec, self.kind = frame.codec, frame.kind
        self.clock = VIDEO_CLOCK if frame.kind == "video" else frame.rate
        if frame.kind == "video":
            self.type = 96
        elif frame.rate == 8000:
            self.type = 0 if frame.codec == "PCMU" else 8       # G.711 at 8 kHz has a number of its own
        else:
            self.type = 97
        self.channel = 0
        self.source = secrets.randbits(32)
        self._number = secrets.randbits(16)

    def _packet(self, time: int, last: bool, *parts: bytes) -> bytes:
        body = b"".join(parts)
        self._number = (self._number + 1) & 0xFFFF
        return struct.pack(">cBHBBHII", b"$", self.channel, len(body) + 12, 0x80, self.type | (0x80 if last else 0),
                           self._number, time, self.source) + body

    def time(self, at: float) -> int:
        return int((at + FIRST) * self.clock) & 0xFFFFFFFF

    def packets(self, at: float, frame: Frame) -> bytes:
        """The packets of a frame, each with the four bytes that go before it inside RTSP."""
        time = self.time(at)
        if self.kind == "audio":
            return self._packet(time, False, frame.data)
        pieces = [piece for unit in units(frame.data) for piece in self._pieces(unit)]
        return b"".join(self._packet(time, number == len(pieces), *piece) for number, piece in enumerate(pieces, 1))

    def _pieces(self, unit: bytes) -> list[tuple[bytes, ...]]:
        """A part of a picture, cut to fit: whole, or in pieces that each say which piece they are."""
        if len(unit) <= PAYLOAD:
            return [(unit,)]
        kind = unit_type(self.codec, unit)
        if self.codec == "H264":
            before, start = bytes([unit[0] & 0xE0 | 28]), 1
        else:
            before, start = bytes([unit[0] & 0x81 | 49 << 1, unit[1]]), 2
        cuts = range(start, len(unit), PAYLOAD)
        return [(before, bytes([kind | (0x80 if cut == start else 0) | (0x40 if cut == cuts[-1] else 0)]),
                 unit[cut:cut + PAYLOAD]) for cut in cuts]


def describe(tracks: list[tuple[Track, Frame]]) -> str:
    """What a stream is made of, for the player (SDP)."""
    lines = ["v=0", f"o=- 0 0 IN IP4 {LOCALHOST}", "s=ICSee Local", f"c=IN IP4 {LOCALHOST}", "t=0 0", "a=control:*",
             "a=range:npt=now-"]
    for number, (track, frame) in enumerate(tracks):
        lines += [f"m={track.kind} 0 RTP/AVP {track.type}", f"a=rtpmap:{track.type} {track.codec}/{track.clock}"]
        if track.kind == "video":
            sets = parameters(track.codec, frame.data)
            coded = {name: base64.b64encode(value).decode() for name, value in sets.items()}
            if track.codec == "H264" and len(coded) == 2:
                lines.append(f"a=fmtp:{track.type} packetization-mode=1;profile-level-id={sets['sps'][1:4].hex()};"
                             f"sprop-parameter-sets={coded['sps']},{coded['pps']}")
            elif track.codec == "H265" and len(coded) == 3:
                lines.append(f"a=fmtp:{track.type} " + ";".join(f"sprop-{name}={coded[name]}"
                                                                for name in ("vps", "sps", "pps")))
        lines.append(f"a=control:trackID={number}")
    return "\r\n".join(lines) + "\r\n"


# ---------------------------------------------------------------- RTSP

class _Player:
    """One connection of a player."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                 find: Callable[[str], Awaitable[Viewer | None]]) -> None:
        self._reader, self._writer, self._find = reader, writer, find
        self._viewer: Viewer | None = None
        self._tracks: list[tuple[Track, Frame]] = []
        self._chosen: list[Track] = []
        self._session = secrets.token_hex(8)
        self._sending: asyncio.Task | None = None

    async def serve(self) -> None:
        try:
            while (request := await self._request()) is not None:
                if not await self._answer(*request):
                    break
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, OSError, ValueError) as error:
            _LOGGER.debug("A player left: %s", type(error).__name__)
        finally:
            if self._sending:
                self._sending.cancel()
            if self._viewer:
                self._viewer.leave()
            self._writer.close()

    async def _request(self) -> tuple[str, str, dict[str, str]] | None:
        """The next request, as (method, address, headers). What a player reports about the
        reception comes in between, and is passed over."""
        while (first := await self._reader.read(1)) == b"$":
            _channel, length = struct.unpack(">BH", await self._reader.readexactly(3))
            await self._reader.readexactly(length)
        if not first:
            return None
        lines = (first + await self._reader.readuntil(b"\r\n\r\n")).decode("utf-8", "replace").strip().split("\r\n")
        method, address, _version = lines[0].split(" ", 2)
        headers = {}
        for line in lines[1:]:
            name, _, value = line.partition(":")
            headers[name.strip().lower()] = value.strip()
        if length := int(headers.get("content-length") or 0):
            if not 0 < length <= MAX_REQUEST:
                raise ValueError("a request too long")
            await self._reader.readexactly(length)
        return method, address, headers

    def _reply(self, headers: dict[str, str], status: int, more: dict[str, str] | None = None, body: str = "") -> None:
        lines = [f"RTSP/1.0 {status} {REASONS[status]}", f"CSeq: {headers.get('cseq', '0')}"]
        lines += [f"{name}: {value}" for name, value in (more or {}).items()]
        if body:
            lines.append(f"Content-Length: {len(body.encode())}")
        self._writer.write(("\r\n".join(lines) + "\r\n\r\n" + body).encode())

    async def _answer(self, method: str, address: str, headers: dict[str, str]) -> bool:
        """Answer a request. False: the connection is to be closed."""
        session = {"Session": f"{self._session};timeout=60"}
        if method == "OPTIONS":
            self._reply(headers, 200, {"Public": METHODS})
        elif method == "DESCRIBE":
            path = urlsplit(address).path.strip("/")
            if self._viewer is None:
                self._viewer = await self._find(path)
            if self._viewer is None or not await self._viewer.feed.ready(READY_TIMEOUT):
                self._reply(headers, 404)
                await self._writer.drain()
                return False
            feed = self._viewer.feed
            self._tracks = [(Track(frame), frame) for frame in (feed.video, feed.audio) if frame]
            self._reply(headers, 200, {"Content-Type": "application/sdp", "Content-Base": address.rstrip("/") + "/"},
                        describe(self._tracks))
        elif method == "SETUP":
            asked, transport = re.search(r"trackID=(\d+)/?$", address), headers.get("transport", "")
            if asked is None or int(asked[1]) >= len(self._tracks):
                self._reply(headers, 404)
            elif "TCP" not in transport.upper():
                self._reply(headers, 461)
            else:
                track = self._tracks[int(asked[1])][0]
                channels = re.search(r"interleaved=(\d+)", transport)
                track.channel = int(channels[1]) & 0xFE if channels else 2 * int(asked[1])
                if track not in self._chosen:
                    self._chosen.append(track)
                self._reply(headers, 200, {**session, "Transport": (
                    f"RTP/AVP/TCP;unicast;interleaved={track.channel}-{track.channel + 1};ssrc={track.source:08X}")})
        elif method == "PLAY":
            if not self._chosen:
                self._reply(headers, 455)
            else:
                self._reply(headers, 200, {**session, "Range": "npt=0.000-"})
                if self._sending is None:
                    self._sending = asyncio.create_task(self._send())
        elif method in ("GET_PARAMETER", "SET_PARAMETER"):
            self._reply(headers, 200, session)
        elif method == "TEARDOWN":
            self._reply(headers, 200, session)
            await self._writer.drain()
            return False
        else:
            self._reply(headers, 501)
        await self._writer.drain()
        return True

    async def _send(self) -> None:
        tracks = {track.kind: track for track in self._chosen}
        with contextlib.suppress(OSError):
            async for at, frame in self._viewer:
                if track := tracks.get(frame.kind):
                    self._writer.write(track.packets(at, frame))
                    await self._writer.drain()
        self._writer.close()                      # the video is over: the player sees the end


class Server:
    """find(path) gives a viewer for the stream at that address, or None when there is none now."""

    def __init__(self, find: Callable[[str], Awaitable[Viewer | None]]) -> None:
        self._find = find
        self._server: asyncio.Server | None = None
        self._serving: set[asyncio.Task] = set()

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._accept, LOCALHOST, 0, limit=MAX_REQUEST)

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        self._serving.add(task)
        try:
            await _Player(reader, writer, self._find).serve()
        finally:
            self._serving.discard(task)

    def address(self, path: str) -> str | None:
        """Where a player finds the stream with this path."""
        if self._server is None:
            return None
        return f"rtsp://{LOCALHOST}:{self._server.sockets[0].getsockname()[1]}/{path}"

    async def stop(self) -> None:
        server, self._server = self._server, None
        if server is not None:
            server.close()
            for task in list(self._serving):
                task.cancel()
            await asyncio.gather(*self._serving, return_exceptions=True)
