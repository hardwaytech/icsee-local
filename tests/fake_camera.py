"""A stand-in camera for the tests: it sleeps and wakes as a solar camera does, and speaks the
cameras' protocol on localhost.

Asleep, its port is closed. Awake, it checks the login (the digest, as a camera does), answers what
the integration asks, and plays a made-up video. When something moved in front of it, it sends its
motion alarm a moment after it woke, and only to whoever has subscribed by then. A real one wakes
for many things that it sends no alarm for, and sends none when somebody woke it.

Everything about it is made up: its serial numbers, its login, its model and its firmware.
"""

import asyncio
import importlib
import json
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
COMPONENT = os.path.join(os.path.dirname(HERE), "custom_components", "icsee_local")

# The integration's package without its __init__.py, which needs Home Assistant: dvrip.py, video.py,
# rtsp.py and watcher.py need none of it, and import each other as members of the package. This is
# what lets tests/protocol run with Python alone.
if "icsee_local" not in sys.modules:
    package = types.ModuleType("icsee_local")
    package.__path__ = [COMPONENT]
    sys.modules["icsee_local"] = package
dvrip = importlib.import_module("icsee_local.dvrip")
heartbeat = importlib.import_module("icsee_local.heartbeat")

HOST = "127.0.0.1"
SERIAL = "0a00test00cam01"
OTHER_SERIAL = "0a00test00cam02"
USER = "admin"
PASSWORD = "made-up-password-1"
MODEL = "SOLAR-TEST"
FIRMWARE = "V9.00.R00.TEST"
BATTERY_TOLD = 2024                  # the number of the message a real camera reports its battery with
PACKET = 8192                        # the most a camera puts in one packet of video

VPS, SPS, PPS = b"\x40\x01\x0c\x01vps", b"\x42\x01\x01\x01sps", b"\x44\x01\xc1pps"
START = b"\x00\x00\x00\x01"


def jpeg(number=0, size=400):
    """`size` bytes that start and end like a JPEG, and tell one picture from the next."""
    head = b"\xff\xd8\xff\xe0\x00\x10JFIF" + number.to_bytes(4, "big")
    return head + b"\x55" * (size - len(head) - 2) + b"\xff\xd9"


def key_picture(size=3000, rate=12, media=0x03, more=0x40):
    """As a real camera's smaller stream has it: the byte with the pictures a second holds something
    else (`more`) in its upper three bits."""
    body = b"".join(START + unit for unit in (VPS, SPS, PPS, b"\x26\x01" + b"\xaa" * size))
    head = bytes([media, more | rate, 0x64, 0x38]) + b"\x01\x02\x03\x04" + len(body).to_bytes(4, "little")
    return b"\x00\x00\x01\xfc" + head + body


def picture(size=900):
    body = START + b"\x02\x01" + b"\xbb" * size
    return b"\x00\x00\x01\xfd" + len(body).to_bytes(4, "little") + body


def sound(size=320, media=14, rate=2):
    return b"\x00\x00\x01\xfa" + bytes([media, rate]) + size.to_bytes(2, "little") + b"\xd5" * size


def film(seconds=2.0, rate=12):
    """A stream as the camera cuts it: (time, packet) for each packet."""
    packets, group = [], rate * 2
    for number in range(int(seconds * rate)):
        frame = key_picture(rate=rate) if number % group == 0 else picture()
        packets += [(number / rate, frame[at:at + PACKET]) for at in range(0, len(frame), PACKET)]
        packets += [(number / rate, sound())] * 2
    return packets


class FakeCamera:
    def __init__(self, *, serial=SERIAL, user=USER, password=PASSWORD, model=MODEL, firmware=FIRMWARE, alarm="PIRAlarm",
                 alarm_after=0.2, percent=83, electable=1, answer_login=True, answer_report=True,
                 report_in_answer=False, pictures=True, answer_picture=True, picture_takes=0.0, in_turn=True,
                 answer_info=True,
                 login_code=None, claim_code=100, video=None, maker="203.0.113.5"):
        self.serial, self.user, self.password = serial, user, password
        self.model, self.firmware = model, firmware
        self.alarm, self.alarm_after = alarm, alarm_after      # alarm=None: what woke it was nothing to tell
        self.percent, self.electable = percent, electable
        self.answer_login, self.answer_report, self.pictures = answer_login, answer_report, pictures
        self.answer_picture, self.answer_info = answer_picture, answer_info
        self.picture_takes = picture_takes                     # over a weak Wi-Fi link: seconds until a picture is there
        self.in_turn = in_turn                                 # and whatever is asked after it waits for it
        self.report_in_answer = report_in_answer               # the battery comes in the answer, not after it
        self.login_code, self.claim_code = login_code, claim_code
        self.video = film() if video is None else video
        self.maker = maker                                     # the maker's server it says it talks to
        self.port = None
        self._soon = []                                        # alarms that are still to come
        self.logins = self.refused = self.pictures_taken = self.connections = 0
        self.asked = []                                        # (message, request), in order, of every connection
        self.raw = b""                                         # everything it was sent
        self._server = None
        self._open = {}                                        # writer: its task
        self._subscribed = []

    # ------------------------------------------------------------ asleep and awake

    async def wake(self, moved=True):
        """`moved`: something moved in front of it. Otherwise somebody woke it."""
        self._server = await asyncio.start_server(self._serve, HOST, self.port or 0)
        self.port = self._server.sockets[0].getsockname()[1]
        if moved and self.alarm:
            self._soon.append(asyncio.get_running_loop().call_later(self.alarm_after, self.move, self.alarm))
        return self

    async def sleep(self):
        server, self._server = self._server, None
        if server is None:
            return
        # Take no more connections, and let those just taken get through: asyncio's server fails on
        # one that is half taken when it is closed.
        for listening in server.sockets:
            asyncio.get_running_loop().remove_reader(listening.fileno())
        for _ in range(3):
            await asyncio.sleep(0)
        server.close()
        for timer in self._soon:
            timer.cancel()
        self._soon.clear()
        tasks = list(self._open.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._subscribed.clear()

    @property
    def held(self):
        """How many connections somebody logged in over holds now."""
        return sum(1 for writer in self._open if getattr(writer, "logged_in", False))

    def move(self, event="PIRAlarm", status="Start"):
        """Something moves in front of it while it is awake."""
        for writer in self._subscribed:
            self._send(writer, dvrip.ALARM, {"AlarmInfo": {"Channel": 0, "Event": event, "Status": status},
                                             "Name": "AlarmInfo"})

    # ------------------------------------------------------------ the protocol

    def _send(self, writer, message, data):
        body = data if isinstance(data, bytes) else json.dumps(data).encode() + b"\n\x00"
        writer.write(dvrip.HEADER.pack(dvrip.MAGIC, 1, 0x2A, 0, message, len(body)) + body)

    async def _serve(self, reader, writer):
        self._open[writer] = asyncio.current_task()
        self.connections += 1
        playing = []
        try:
            while True:
                header = await reader.readexactly(dvrip.HEADER.size)
                message, length = dvrip.HEADER.unpack(header)[4:]
                body = await reader.readexactly(length)
                self.raw += header + body
                request = dvrip.unpack(body)
                self.asked.append((message, request))
                if message != dvrip.LOGIN and request.get("SessionID") != "0x0000002A":
                    continue
                if message == dvrip.VIDEO_START and request["OPMonitor"]["Action"] == "Start":
                    self._send(writer, message + 1, {"Ret": 100})
                    playing.append(asyncio.create_task(self._play(writer)))
                else:
                    if message == dvrip.PICTURE and self.picture_takes and self.in_turn:
                        await asyncio.sleep(self.picture_takes)
                    self._answer(writer, message, request)
                await writer.drain()
        except (asyncio.IncompleteReadError, OSError):
            pass
        finally:
            for task in playing:
                task.cancel()
            if writer in self._subscribed:
                self._subscribed.remove(writer)
            self._open.pop(writer, None)
            writer.close()

    def _answer(self, writer, message, request):
        if message == dvrip.LOGIN:
            self.logins += 1
            if not self.answer_login:
                return
            right = (self.user, dvrip.password_digest(self.password))
            right = (request.get("UserName"), request.get("PassWord")) == right
            code = self.login_code or (100 if right else 203)
            self.refused += not right
            writer.logged_in = code == 100
            self._send(writer, message + 1, {"AliveInterval": 30, "Ret": code, "SessionID": "0x0000002A"})
        elif message == dvrip.SYSTEM_INFO and self.answer_info:
            self._send(writer, message + 1, {"Name": "SystemInfo", "Ret": 100, "SystemInfo": {
                "SerialNo": self.serial, "DeviceModel": self.model, "SoftWareVersion": self.firmware}})
        elif message == dvrip.READ_SETTING:
            name = request["Name"]
            known = {dvrip.HEARTBEAT: {"HeartBeatServIp": self.maker}}
            self._send(writer, message + 1, {"Name": name, "Ret": 100, name: known[name]} if name in known
                       else {"Name": name, "Ret": 607})
        elif message == dvrip.ALARM_SUBSCRIBE:
            self._send(writer, message + 1, {"Name": "", "Ret": 100})
            self._subscribed.append(writer)
        elif message == dvrip.PICTURE and self.answer_picture:
            self.pictures_taken += 1
            answer = jpeg(self.pictures_taken) if self.pictures else {"Ret": 103}
            if self.picture_takes and not self.in_turn:
                loop = asyncio.get_running_loop()
                self._soon.append(loop.call_later(self.picture_takes, self._send, writer, message + 1, answer))
            else:
                self._send(writer, message + 1, answer)
        elif message == dvrip.REPORT and self.answer_report:
            if self.report_in_answer:
                self.tell_battery(writer, message + 1)
            else:
                self._send(writer, message + 1, {"Name": "OPTUpData", "Ret": 100})
                self.tell_battery(writer)
        elif message == dvrip.VIDEO_CLAIM:
            self._send(writer, message + 1, {"Name": "OPMonitor", "Ret": self.claim_code})
        elif message == dvrip.KEEP_ALIVE:
            self._send(writer, message + 1, {"Name": "KeepAlive", "Ret": 100})

    def tell_battery(self, writer=None, message=BATTERY_TOLD):
        for each in [writer] if writer else self._subscribed:
            self._send(each, message, {"Dev.ElectCapacity": {
                "electable": self.electable, "level": 1, "percent": self.percent}, "Name": "Dev.ElectCapacity"})

    async def _play(self, writer):
        """The film, over and over, at its own speed."""
        loop = asyncio.get_running_loop()
        began, lasts = loop.time(), self.video[-1][0] + 1 / 12
        while True:
            for at, packet in self.video:
                await asyncio.sleep(max(0.0, began + at - loop.time()))
                self._send(writer, dvrip.VIDEO_DATA, packet)
                await writer.drain()
            began += lasts


class FakeChip:
    """The network chip of a camera: what holds the connection over which it is woken.

    Told to wake with the key it gave, it says that it is awake, opens the camera's port a moment
    later, closes its connection and makes a new one with another key, as the real one was seen to do."""

    def __init__(self, camera=None, serial=SERIAL, opens_after=0.05):
        self.serial, self.camera, self.opens_after = serial.encode().ljust(16, b"\x00"), camera, opens_after
        self.keys = []
        self.heard = []                      # every message it was sent
        self.woken = self.ignored = 0
        self.deaf = False
        self.reader = self.writer = None
        self._tasks = set()

    async def connect(self, port, asleep=True):
        self.port = port
        self.reader, self.writer = await asyncio.open_connection(HOST, port)
        self.keys.append(b"@xm" + os.urandom(10).replace(b"\x00", b"\x01") + bytes(3))
        self.writer.write(heartbeat.pack(b"M1GQ", self.serial * 2 + self.keys[-1]))
        where = b"203.0.113.77".ljust(40, b"\x00")
        self.writer.write(heartbeat.pack(b"M1RQ", self.serial * 2 + where))
        self.say(asleep)
        self._later(self._listen(self.reader, self.keys[-1]))
        return self

    def say(self, asleep):
        numbers = b"".join(number.to_bytes(4, "little") for number in (70, 90, 2, 0 if asleep else 20))
        self.writer.write(heartbeat.pack(b"M1HB", self.serial + numbers + bytes(18),
                                         b"0000" + (b"\x00\x00" if asleep else b"\x01\x00")))

    def _later(self, work):
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _listen(self, reader, key):
        messages = heartbeat.Reader()
        try:
            while data := await reader.read(4096):
                for message in messages.feed(data):
                    self.heard.append(message.raw)
                    if message.tag != b"M1WQ" or self.deaf:
                        continue
                    if message.body == key:
                        self.woken += 1
                        self._later(self.wake(moved=False))
                    else:
                        self.ignored += 1
        except OSError:
            pass

    async def wake(self, moved=True):
        """The camera wakes: something moved in front of it, or it was told to."""
        self.say(asleep=False)
        await asyncio.sleep(self.opens_after)
        if self.camera:
            await self.camera.wake(moved)
        self.writer.close()
        await self.connect(self.port, asleep=False)

    async def sleep(self):
        """The camera goes back to sleep."""
        if self.camera:
            await self.camera.sleep()
        self.say(asleep=True)

    async def close(self):
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        if self.writer:
            self.writer.close()


class FakeMaker:
    """The server of the maker that wakes a camera for the app."""

    def __init__(self, answers_after=0.0):
        self.answers_after = answers_after
        self.said = b""                      # everything it was sent, over every connection
        self.said_first = b""                # and what of it came before it had answered
        self.connections = 0
        self.key = self._writer = None
        self.port = 0

    async def start(self):
        self._server = await asyncio.start_server(self._serve, HOST, self.port)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def _serve(self, reader, writer):
        self.connections += 1
        self._writer, messages = writer, heartbeat.Reader()
        try:
            while data := await reader.read(4096):
                self.said += data
                for message in messages.feed(data):
                    serial = message.body[:16]
                    if message.tag == b"M1GQ":
                        self.key = message.body[32:48]
                        await asyncio.sleep(self.answers_after)
                        self.said_first = self.said
                        every = (120).to_bytes(8, "little")
                        writer.write(heartbeat.pack(b"M1GP", serial + every + b"Success OK" + bytes(2)))
                    elif message.tag == b"M1RQ":
                        writer.write(heartbeat.pack(b"M1RP", serial + bytes(4) + b"Success OK" + bytes(6)))
        except OSError:
            pass
        finally:
            if self._writer is writer:
                self._writer = None
            writer.close()

    @property
    def connected(self):
        return self._writer is not None

    def send(self, data):
        self._writer.write(data)

    def wake(self):
        """Somebody opens the camera in the app."""
        self.send(heartbeat.pack(b"M1WQ", self.key))

    def hang_up(self):
        self._writer.close()

    async def stop(self):
        self._server.close()
        if self._writer:
            self._writer.close()
