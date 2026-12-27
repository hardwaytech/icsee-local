"""One video stream of one camera, shared by everyone who looks at it.

The camera sends its video once, over one connection (dvrip.py). A feed hands every frame to each
of its viewers, and gives a new one everything since the last key picture first, so that its video
starts at once instead of at the next key picture, up to two seconds later.

The camera puts no usable time on its frames, so the feed does: evenly spaced, as the camera says
it takes them, and pulled gently towards the time they really arrive. A camera that takes fewer
pictures than it says (at night, for example) stays in step that way.

This module does not import Home Assistant.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections import deque

from .dvrip import Frame

MAX_WAITING = 400         # frames a viewer may fall behind before it skips to the next key picture
PULL = 0.1                # how much of the distance to the real time is made up at each frame
SOUND_WAIT = 0.4          # a stream whose first picture is this old and has no sound yet has none
DEFAULT_RATE = 12         # pictures a second, for a camera that does not say

_PARAMETERS = {"H264": {7: "sps", 8: "pps"}, "H265": {32: "vps", 33: "sps", 34: "pps"}}


def units(data: bytes) -> list[bytes]:
    """The parts (NAL units) of a picture, without their start codes."""
    return [part for part in (piece.rstrip(b"\x00") for piece in data.split(b"\x00\x00\x01")) if part]


def unit_type(codec: str, unit: bytes) -> int:
    return unit[0] & 0x1F if codec == "H264" else unit[0] >> 1 & 0x3F


def parameters(codec: str, data: bytes) -> dict[str, bytes]:
    """The parameter sets in a key picture, which a player needs before the first picture:
    {"sps": ..., "pps": ...}, and "vps" too for H.265."""
    wanted = _PARAMETERS[codec]
    return {wanted[kind]: unit for unit in units(data) if (kind := unit_type(codec, unit)) in wanted}


class _Clock:
    """The time of each frame of one kind, in seconds since the feed began."""

    def __init__(self) -> None:
        self._last: float | None = None
        self._step = 0.0

    def next(self, now: float, lasts: float) -> float:
        if self._last is None:
            at = now
        else:
            due = self._last + self._step
            at = max(self._last + 0.001, due + PULL * (now - due))
        self._last, self._step = at, lasts
        return at


class Viewer:
    """What one viewer gets: `async for at, frame in viewer`, until the feed ends."""

    def __init__(self, feed: Feed, begin: list[tuple[float, Frame]]) -> None:
        self._feed = feed
        self._waiting = deque(begin)
        self._more = asyncio.Event()
        self._more.set()
        self._skipping = False

    @property
    def feed(self) -> Feed:
        return self._feed

    def give(self, item: tuple[float, Frame] | None) -> None:
        if item is not None:
            if len(self._waiting) >= MAX_WAITING:        # too slow: what waits is too old to show
                self._waiting.clear()
                self._skipping = True
            if self._skipping:
                if not item[1].key:
                    return
                self._skipping = False
            self._waiting.append(item)
        self._more.set()

    def __aiter__(self) -> Viewer:
        return self

    async def __anext__(self) -> tuple[float, Frame]:
        while not self._waiting:
            if self._feed.over:
                raise StopAsyncIteration
            self._more.clear()
            await self._more.wait()
        return self._waiting.popleft()

    def leave(self) -> None:
        self._feed.left(self)


class Feed:
    def __init__(self, on_empty=None) -> None:
        self._on_empty = on_empty                       # called when the last viewer left
        self._viewers: set[Viewer] = set()
        self._recent: list[tuple[float, Frame]] = []    # everything since the last key picture
        self._clocks = {"video": _Clock(), "audio": _Clock()}
        self._began: float | None = None
        self._rate = DEFAULT_RATE
        self._changed = asyncio.Event()
        self.video: Frame | None = None                 # the first key picture, and the first bit of sound:
        self.audio: Frame | None = None                 # they say what the stream is made of
        self.over = False

    @property
    def viewers(self) -> int:
        return len(self._viewers)

    def push(self, frame: Frame) -> None:
        now = asyncio.get_running_loop().time()
        if frame.kind == "video":
            if frame.key:
                self._rate = frame.rate or self._rate
                self._recent.clear()
                self.video = self.video or frame
            elif not self.video:
                return
            lasts = 1 / self._rate
        else:
            self.audio = self.audio or frame
            lasts = len(frame.data) / frame.rate
            if not self.video:
                return
        if self._began is None:
            self._began = now
        item = (self._clocks[frame.kind].next(now - self._began, lasts), frame)
        self._recent.append(item)
        for viewer in self._viewers:
            viewer.give(item)
        self._changed.set()

    async def ready(self, timeout: float) -> bool:
        """Wait until it is known what the stream is made of. False: nothing came."""
        with contextlib.suppress(asyncio.TimeoutError):
            async with asyncio.timeout(timeout):
                while not self.video and not self.over:
                    self._changed.clear()
                    await self._changed.wait()
        if self.video and not self.audio and not self.over:
            with contextlib.suppress(asyncio.TimeoutError):
                async with asyncio.timeout(SOUND_WAIT):
                    while not self.audio and not self.over:
                        self._changed.clear()
                        await self._changed.wait()
        return self.video is not None and not self.over

    def join(self) -> Viewer:
        viewer = Viewer(self, self._recent)
        self._viewers.add(viewer)
        return viewer

    def left(self, viewer: Viewer) -> None:
        if viewer in self._viewers:
            self._viewers.remove(viewer)
            if not self._viewers and self._on_empty:
                self._on_empty()

    def end(self) -> None:
        self.over = True
        self._changed.set()
        for viewer in self._viewers:
            viewer.give(None)
