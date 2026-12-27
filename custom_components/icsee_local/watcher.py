"""Watching a camera that sleeps.

A solar camera sleeps almost all the time. Its own motion sensor (PIR) wakes it, it stays awake
for about 12 seconds, and only then does its port answer: that a port opened is the first sign
that something happened. So the port is tried twice a second, which a sleeping camera does not
notice, and when it opens there is one short visit (Watch._visit):

    1. one login, and a picture at once, before anything else is asked: the camera takes about 0.2 s
       to answer any request, and what woke it does not wait
    2. the camera's serial number has to be the one that is set up, or the picture is thrown away.
       Then the picture is shown and the wake-up is told as a motion, in this order, so that an
       automation that starts with the motion finds the picture there. A wake-up is a motion: a camera that was watched for two weeks sent an alarm in only
       one wake-up out of five, although it is its motion sensor that wakes it. The iCSee app wakes
       a camera too, and nothing the camera says tells the two apart
    3. a subscription to its alarms. The camera sends its motion alarm, if it does, 1.4 s after the
       port opened in the middle, 2.9 s at most, and only to whoever is subscribed by then
    4. its battery
    5. the connection is closed 3 s after the port opened, or 2 s after a motion

A connection keeps a camera awake and uses up its battery, so none is held for longer than that,
unless someone wants the camera awake: "Keep awake" is on, or somebody is looking at its video.
Even then it is let go after HOLD_LIMIT, and left alone until it has slept.

Nothing here wakes a camera: no request on the local network is known to do that.

This module does not import Home Assistant.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import statistics
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime

from . import dvrip
from .dvrip import About, Battery, LoginRefused, ProtocolError, Session
from .video import Feed, Viewer

_LOGGER = logging.getLogger(__name__)

PROBE_TIMEOUT = 0.5       # how long a try waits for the port; an awake camera answers in a few hundredths
PROBE_EVERY = 0.5         # from the start of a try to the start of the next
FIRST_PICTURE = 1.5       # how long the picture of a wake-up may hold up the news of the motion
WAKE_GAP = 5.0            # a single try fails now and then during a wake-up: asleep is this long without an answer
ALARM_WAIT = 3.0          # how long after the port opened a visit waits for the motion alarm
LINGER = 2.0              # how long after a motion, so that an automation can still turn "Keep awake" on
FEED_LINGER = 5.0         # a video nobody looks at is kept this long, for a player that comes back
HOLD_LIMIT = 300.0        # the longest a camera is kept awake in one go
SAME_ALARM = 1.0          # the same alarm, told over several connections
FRESH = 0.4               # a picture younger than this is not taken again
MAX_FAILURES = 3          # logins in a row that did not work, without being refused...
FAILURE_PAUSE = 3600.0    # ...and how long no other is tried

WAKE_UP = "wake-up"        # what a motion is called that is known from the wake-up alone
NEAR = 3                   # percent: two readings of a battery this close agree
MOTION_ALARMS = frozenset({"PIRAlarm", "HumanDetect", "appEventHumanDetectAlarm", "MotionDetect", "VideoMotion"})

REFUSED = "login_refused"
OTHER_CAMERA = "other_camera"


@dataclass(frozen=True)
class Camera:
    """A camera as it was set up. An empty serial number takes any camera."""
    name: str
    host: str
    user: str
    password: str = field(repr=False)
    serial: str = ""


def fingerprint(user: str, password: str) -> str:
    """Tells two logins apart without holding either."""
    return hashlib.sha256(f"{user}\n{password}".encode()).hexdigest()[:16]


@dataclass(frozen=True)
class Picture:
    data: bytes = field(repr=False)
    taken: datetime
    motion: bool               # whether there was a motion in the 5 s before


class Steady:
    """The percentage of a battery, without a camera's odd readings: one said 74, 51 and 74 at three
    wake-ups in a row, and went back and forth between 73 and 74 all evening.

    What counts is the middle one of the last three readings, one per wake-up, if another of them
    agrees with it. So a single odd one is never shown, and a real change is shown when a second
    reading confirms it. If no two agree, but all three go up or all go down, the middle one counts
    too: a battery that runs down fast is followed, one reading behind. A change by one is only
    shown when three readings in a row say it."""

    def __init__(self) -> None:
        self.shown: int | None = None
        self._last: list[int] = []

    def read(self, percent: int, again: bool = False) -> int | None:
        """Take a reading, and say what to show. `again`: it is another one of the same wake-up,
        and takes the place of the one before."""
        last = self._last = [*(self._last[:-1] if again else self._last[-2:]), percent]
        middle = statistics.median_high(last) if len(last) == 3 else percent
        agree = sum(abs(each - middle) <= NEAR for each in last) >= 2
        one_way = len(last) == 3 and last in (sorted(last), sorted(last, reverse=True))
        same = len(last) == 3 and len(set(last)) == 1
        if (agree or one_way) and (self.shown is None or same or abs(middle - self.shown) > 1):
            self.shown = middle
        return self.shown


class NeverWoke(ProtocolError):
    """The camera slept all the time it was waited for."""


@dataclass(frozen=True)
class Met:
    """What is known of a camera after the first visit."""
    about: About
    picture: Picture | None
    battery: Battery | None
    woke: datetime


async def meet(host: str, user: str, password: str, wait: float) -> Met:
    """Wait up to `wait` seconds until the camera at this address wakes, then visit it: one login.
    Raises NeverWoke, LoginRefused, or ProtocolError."""
    now = asyncio.get_running_loop().time
    end = now() + wait
    began = now()
    while (opened := await dvrip.connect(host, PROBE_TIMEOUT)) is None:
        if now() >= end:
            raise NeverWoke("it did not wake")
        await asyncio.sleep(max(0.0, began + PROBE_EVERY - now()))
        began = now()
    woke = datetime.now(UTC)
    told: asyncio.Future[Battery] = asyncio.get_running_loop().create_future()
    session = Session(*opened, on_battery=lambda battery: None if told.done() else told.set_result(battery))
    try:
        await session.login(user, password)
        about = await session.about()
        picture = battery = None
        with contextlib.suppress(ProtocolError, asyncio.TimeoutError):       # it can do without
            if data := await session.picture():
                picture = Picture(data, datetime.now(UTC), False)
            await session.report_battery()
            battery = await asyncio.wait_for(told, 1.5)
        return Met(about, picture, battery, woke)
    finally:
        await session.close()


class Watch:
    """One camera, from start() to stop().

    on_change()   something below changed
    on_motion()   something moved: the camera woke, or told a motion while it was awake
    """

    def __init__(self, camera: Camera, on_change: Callable[[], None], on_motion: Callable[[], None]) -> None:
        self.camera = camera
        self._on_change, self._on_motion = on_change, on_motion
        self.awake = False
        self.keep_awake = False
        self.paused = False
        self.problem: str | None = None               # why the camera is not logged in to any more
        self.about: About | None = None
        self.battery: Battery | None = None           # as the camera last reported it
        self.percent: int | None = None               # its percentage, once it is steady
        self._steady = Steady()
        self._read_at: datetime | None = None         # the wake-up of the last reading
        self.picture: Picture | None = None
        self.last_wake: datetime | None = None
        self.last_motion: datetime | None = None
        self.alarm: str | None = None                 # what the camera called the last motion, or WAKE_UP
        self.resting = False                          # it was held for HOLD_LIMIT: left alone until it has slept
        self._seen = 0.0                              # when the camera last answered, by the loop's clock
        self._moved = float("-inf")                   # when there last was a motion
        self._alarmed = float("-inf")                 # when it last told one itself
        self._woken = float("-inf")                   # when the wake-up began that was told as a motion
        self._held_since: float | None = None
        self._lookers = 0                             # who looks at its still pictures as they come
        self._visiting: Session | None = None         # the connection of the visit there is now
        self._hold: Session | None = None             # the connection that keeps it awake
        self._feeds: dict[str, tuple[Feed, Session]] = {}
        self._opening = asyncio.Lock()
        self._taking = asyncio.Lock()
        self._failures = 0
        self._no_login_until = 0.0
        self._task: asyncio.Task | None = None
        self._others: set[asyncio.Task] = set()

    # ------------------------------------------------------------ start and stop

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name=f"icsee_local watch {self.camera.name}")

    def begin_with(self, met: Met) -> None:
        """Before start(): the camera was visited a moment ago. This wake-up is taken as seen, so
        that it is not logged in to a second time."""
        self.about, self.picture, self.last_wake = met.about, met.picture, met.woke
        if met.battery:
            self._told_battery(met.battery)
        self.awake, self._seen = True, asyncio.get_running_loop().time()

    async def stop(self) -> None:
        tasks = [task for task in (self._task, *self._others) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._task = None
        await self._let_go()
        self.awake = False

    async def pause(self) -> None:
        """Leave the camera to someone else (Reconfigure, which logs in to it) until resume()."""
        self.paused = True
        await self.stop()

    def resume(self) -> None:
        if self.paused:
            self.paused = False
            self.start()

    def set_keep_awake(self, on: bool) -> None:
        """Keep the camera awake from its next wake-up on, or from now if it is awake."""
        self.keep_awake = on
        if on:
            self.resting = False
        self._on_change()

    def rename(self, name: str) -> None:
        self.camera = replace(self.camera, name=name)

    def _soon(self, work) -> None:
        task = asyncio.create_task(work)
        self._others.add(task)
        task.add_done_callback(self._others.discard)

    # ------------------------------------------------------------ the watch

    async def _run(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            began = loop.time()
            try:
                await self._look(loop)
            except (ProtocolError, OSError) as error:
                _LOGGER.debug("Camera %s: %s", self.camera.name, error)
            await asyncio.sleep(max(0.0, began + PROBE_EVERY - loop.time()))

    async def _look(self, loop: asyncio.AbstractEventLoop) -> None:
        """One try of the port, and what follows from it."""
        if self._held():
            self._seen = loop.time()
            if self._held_since is None:
                self._held_since = self._seen
            if self._seen - self._held_since >= HOLD_LIMIT:
                _LOGGER.info("Camera %s was kept awake for %d minutes and is let go, to save its battery",
                             self.camera.name, HOLD_LIMIT // 60)
                self.resting, self.keep_awake = True, False
                await self._let_go()
                self._on_change()
            elif self._hold and not self._wanted():
                hold, self._hold = self._hold, None
                await hold.close()
            return
        self._held_since = None
        opened = await dvrip.connect(self.camera.host, PROBE_TIMEOUT)
        now = loop.time()
        if opened is None:
            if self.awake and now - self._seen >= WAKE_GAP:
                self.awake = self.resting = False
                self._on_change()
            return
        self._seen = now
        woke = not self.awake
        if woke:
            self.awake, self.last_wake = True, datetime.now(UTC)
            self._on_change()
        if (woke or self._wanted()) and self._may_log_in():
            await self._visit(opened, now, woke)
        else:
            opened[1].close()

    def _held(self) -> bool:
        """Whether a connection of ours keeps the camera awake."""
        if self._hold and not self._hold.alive:
            self._hold = None
        return self._hold is not None or any(session.alive for _feed, session in self._feeds.values())

    def _may_log_in(self) -> bool:
        return not self.problem and not self.paused and asyncio.get_running_loop().time() >= self._no_login_until

    def _wanted(self) -> bool:
        return (self.keep_awake or self._lookers > 0) and not self.resting

    async def _let_go(self) -> None:
        """Close every connection to the camera."""
        hold, self._hold = self._hold, None
        if hold:
            await hold.close()
        for feed, session in list(self._feeds.values()):
            feed.end()
            await session.close()
        self._feeds.clear()

    # ------------------------------------------------------------ a visit

    async def _enter(self, opened: tuple, woke_at: float | None = None, **handlers) -> Session:
        """Log in over a connection just opened, once, and make sure it is the right camera.
        `woke_at`: it just woke, so there was a motion, which is told here with a picture."""
        picture = None
        session = Session(*opened, on_alarm=self._alarm, on_battery=self._told_battery, **handlers)
        try:
            await session.login(self.camera.user, self.camera.password)
            if woke_at is not None:
                picture = await self._first_picture(session)
            about = await session.about()
            if self.camera.serial and about.serial != self.camera.serial:
                self.problem = OTHER_CAMERA
                _LOGGER.warning("Another camera answers at the address of camera %s, %s. It is left alone until the "
                                "address is changed with Reconfigure", self.camera.name, self.camera.host)
                self._on_change()
                raise ProtocolError("another camera answers at its address")
            if woke_at is not None:
                self._woken = woke_at
                if picture:
                    self.picture = picture
                    self._on_change()
                self._motion(WAKE_UP)
            await session.subscribe()
        except LoginRefused as error:
            self.problem = REFUSED
            _LOGGER.warning("Camera %s: %s. It is not tried again until the login is changed with Reconfigure: "
                            "several wrong logins in a row lock a camera's account", self.camera.name, error)
            await session.close()
            self._on_change()
            raise
        except BaseException as error:
            await session.close()
            if isinstance(error, ProtocolError) and not self.problem:
                self._failures += 1
                if self._failures >= MAX_FAILURES:
                    self._failures = 0
                    self._no_login_until = asyncio.get_running_loop().time() + FAILURE_PAUSE
                    _LOGGER.warning("Camera %s woke, but %d logins in a row did not work (%s). The next is tried in "
                                    "an hour", self.camera.name, MAX_FAILURES, error)
            raise
        self._failures = 0
        if about != self.about:
            self.about = about
            self._on_change()
        return session

    async def _visit(self, opened: tuple, opened_at: float, woke: bool) -> None:
        loop = asyncio.get_running_loop()
        session = self._visiting = await self._enter(opened, opened_at if woke else None)
        try:
            if not woke:
                await self._take(session)
            with contextlib.suppress(ProtocolError):         # a camera that does not know the request
                await session.report_battery()
            while session.alive:
                until = max(opened_at + ALARM_WAIT, self._moved + LINGER)
                if loop.time() >= until:
                    break
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(session.ended(), min(0.2, until - loop.time()))
        except BaseException:
            await session.close()
            raise
        finally:
            self._visiting = None
        self._seen = loop.time()
        if self._wanted() and session.alive:
            self._hold, self._held_since = session, self._seen
        else:
            await session.close()

    def _motion(self, what: str) -> None:
        self._moved, self.last_motion, self.alarm = asyncio.get_running_loop().time(), datetime.now(UTC), what
        self._on_motion()
        self._on_change()

    def _alarm(self, event: str) -> None:
        now = asyncio.get_running_loop().time()
        if event not in MOTION_ALARMS:
            _LOGGER.debug("Camera %s told an alarm that is no motion: %s", self.camera.name, event)
            return
        if now - self._alarmed < SAME_ALARM:
            return
        self._alarmed = now
        if now - self._woken < ALARM_WAIT:           # about the motion that woke it, which was told already
            self._moved, self.alarm = now, event
        else:
            self._motion(event)
        if session := self._session():
            self._soon(self._take(session))

    def _told_battery(self, battery: Battery) -> None:
        percent = self._steady.read(battery.percent, again=self._read_at is not None and self._read_at == self.last_wake)
        self._read_at = self.last_wake
        if (battery, percent) != (self.battery, self.percent):
            self.battery, self.percent = battery, percent
            self._on_change()

    # ------------------------------------------------------------ pictures

    def _session(self) -> Session | None:
        """A connection there is anyway."""
        return next((session for session in (self._hold, self._visiting, *(s for _f, s in self._feeds.values()))
                     if session is not None and session.alive), None)

    async def _first_picture(self, session: Session) -> Picture | None:
        """The picture of a wake-up. It is not kept here: whose picture it is, is not known yet."""
        try:
            data = await session.picture(FIRST_PICTURE)
        except ProtocolError as error:
            _LOGGER.debug("Camera %s sent no picture when it woke: %s", self.camera.name, error)
            return None
        return Picture(data, datetime.now(UTC), True) if data else None

    async def _take(self, session: Session) -> None:
        """Have the camera take a picture, and keep it."""
        now = asyncio.get_running_loop().time
        async with self._taking:
            try:
                data = await session.picture()
            except ProtocolError as error:
                _LOGGER.debug("Camera %s sent no picture: %s", self.camera.name, error)
                return
            if data:
                self.picture = Picture(data, datetime.now(UTC), now() - self._moved < 5.0)
                self._on_change()

    async def current_picture(self) -> bytes | None:
        """The last picture. While a connection is held anyway, one taken now."""
        session = self._session()
        if session and not self._taking.locked() and (
                self.picture is None or (datetime.now(UTC) - self.picture.taken).total_seconds() > FRESH):
            await self._take(session)
        return self.picture.data if self.picture else None

    @contextlib.contextmanager
    def looking(self):
        """While somebody looks at the camera's pictures as they come, it is kept awake once it woke."""
        self._lookers += 1
        try:
            yield
        finally:
            self._lookers -= 1

    # ------------------------------------------------------------ video

    @property
    def can_play(self) -> bool:
        return self.awake and not self.resting and not self.problem

    async def video(self, stream: str) -> Viewer | None:
        """A viewer for "low" or "high", or None while the camera sleeps. Ends with viewer.leave()."""
        async with self._opening:
            feed, session = self._feeds.get(stream, (None, None))
            if feed and session.alive and not feed.over:
                return feed.join()
            if not self.can_play or not self._may_log_in():
                return None
            opened = await dvrip.connect(self.camera.host, 2 * PROBE_TIMEOUT)
            if opened is None:
                return None
            feed = Feed(on_empty=lambda: self._soon(self._unwatched(stream, feed)))
            try:
                session = await self._enter(opened, on_frame=feed.push)
            except (ProtocolError, OSError):
                return None
            try:
                await session.start_video(stream)
            except (ProtocolError, OSError):
                await session.close()
                return None
            self._feeds[stream] = feed, session
            self._soon(self._until_over(stream, feed, session))
            return feed.join()

    async def _until_over(self, stream: str, feed: Feed, session: Session) -> None:
        """The camera ended the video, or it was closed here: its viewers are told."""
        await session.ended()
        feed.end()
        if self._feeds.get(stream, (None,))[0] is feed:
            del self._feeds[stream]

    async def _unwatched(self, stream: str, feed: Feed) -> None:
        await asyncio.sleep(FEED_LINGER)
        current, session = self._feeds.get(stream, (None, None))
        if current is feed and not feed.viewers:
            await session.close()
