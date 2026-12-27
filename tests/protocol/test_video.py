"""The camera's packets, the frames in them, and the video server Home Assistant's players open.

    python3 -m unittest tests.protocol.test_video
"""

import asyncio
import base64
import importlib
import re
import struct
import unittest

from tests.fake_camera import HOST, PPS, SPS, START, VPS, FakeCamera, key_picture, picture, sound

dvrip = importlib.import_module("icsee_local.dvrip")
rtsp = importlib.import_module("icsee_local.rtsp")
video = importlib.import_module("icsee_local.video")


class PacketTest(unittest.TestCase):
    def test_the_digest_of_an_empty_password_is_the_one_these_cameras_are_known_for(self):
        self.assertEqual(dvrip.password_digest(""), "tlJwpbo6")

    def test_a_packet_has_a_header_of_twenty_bytes_and_ends_its_json(self):
        packet = dvrip.pack(1006, {"Name": "KeepAlive"}, 0x2A, 7)
        self.assertEqual(dvrip.HEADER.size, 20)
        self.assertEqual(dvrip.HEADER.unpack(packet[:20]), (0xFF, 0, 0x2A, 7, 1006, len(packet) - 20))
        self.assertTrue(packet.endswith(b"}\n\x00"))

    def test_a_battery_is_believed_only_when_the_camera_knows_it(self):
        def told(percent, electable):
            return dvrip.battery_of({"Dev.ElectCapacity": {"percent": percent, "electable": electable}})
        self.assertEqual(told(83, 0), dvrip.Battery(83, False))
        self.assertEqual(told(83, 1), dvrip.Battery(83, True))
        self.assertEqual(told(100, 2), dvrip.Battery(100, False))
        for percent, electable in ((15, 3), (-1, 0), (255, 1), (None, 1), (True, 1), (50, None)):
            self.assertIsNone(told(percent, electable))
        self.assertIsNone(dvrip.battery_of({}))


class FrameTest(unittest.TestCase):
    def test_frames_come_out_whole_however_the_stream_is_cut(self):
        stream = key_picture() + sound() + picture() + b"\x00\x00\x01\xf9\x00\x00\x04\x00abcd" + picture()
        for cut in (1, 7, 100, 8192):
            reader = dvrip.FrameReader()
            frames = [frame for at in range(0, len(stream), cut) for frame in reader.feed(stream[at:at + cut])]
            self.assertEqual([(frame.kind, frame.codec, frame.key) for frame in frames],
                             [("video", "H265", True), ("audio", "PCMA", False), ("video", "H265", False),
                              ("video", "H265", False)])
            self.assertEqual((frames[0].rate, frames[1].rate, len(frames[1].data)), (12, 8000, 320))

    def test_a_stream_out_of_step_goes_on_at_the_next_key_picture(self):
        reader = dvrip.FrameReader()
        frames = list(reader.feed(b"rubbish" * 40 + picture()[3:] + key_picture() + picture()))
        self.assertEqual([frame.key for frame in frames], [True, False])

    def test_a_picture_before_the_first_key_picture_is_dropped(self):
        self.assertEqual(list(dvrip.FrameReader().feed(picture())), [])

    def test_the_parameter_sets_are_found(self):
        frame, = dvrip.FrameReader().feed(key_picture())
        self.assertEqual(video.parameters("H265", frame.data), {"vps": VPS, "sps": SPS, "pps": PPS})


class ClockTest(unittest.TestCase):
    def test_pictures_are_evenly_spaced_and_stay_near_the_real_time(self):
        clock = video._Clock()
        times = [clock.next(number / 8, 1 / 12) for number in range(200)]       # it says 12 a second, and takes 8
        self.assertTrue(all(later > earlier for earlier, later in zip(times, times[1:], strict=False)))
        self.assertLess(abs(times[-1] - 199 / 8), 0.5)


class TrackTest(unittest.TestCase):
    def pieces(self, codec, unit):
        track = rtsp.Track(dvrip.Frame("video", codec, 12, b"", key=True))
        stream, packets = track.packets(0.0, dvrip.Frame("video", codec, 0, START + unit)), []
        while stream:
            length = struct.unpack(">H", stream[2:4])[0]
            packets.append(stream[4:4 + length])
            stream = stream[4 + length:]
        return packets

    def test_a_large_picture_is_cut_and_can_be_put_together_again(self):
        body = bytes(range(1, 256)) * 20
        for codec, head, rebuild in (
                ("H265", b"\x26\x01", lambda p: bytes([p[0] & 0x81 | (p[2] & 0x3F) << 1, p[1]])),
                ("H264", b"\x65", lambda p: bytes([p[0] & 0xE0 | p[1] & 0x1F]))):
            packets = self.pieces(codec, head + body)
            before = 3 if codec == "H265" else 2
            payloads = [packet[12:] for packet in packets]
            self.assertGreater(len(packets), 3)
            self.assertEqual(rebuild(payloads[0]) + b"".join(payload[before:] for payload in payloads), head + body)
            self.assertEqual([bool(payload[before - 1] & 0x80) for payload in payloads],
                             [True] + [False] * (len(packets) - 1))
            self.assertEqual([bool(payload[before - 1] & 0x40) for payload in payloads],
                             [False] * (len(packets) - 1) + [True])
            self.assertEqual([bool(packet[1] & 0x80) for packet in packets], [False] * (len(packets) - 1) + [True])
            numbers = [struct.unpack(">H", packet[2:4])[0] for packet in packets]
            self.assertEqual([(number - numbers[0]) & 0xFFFF for number in numbers], list(range(len(packets))))


class Player:
    """The least a player does, over one connection."""

    def __init__(self, address):
        self.address, self.number = address, 0

    async def open(self):
        port = int(re.search(r":(\d+)/", self.address)[1])
        self.reader, self.writer = await asyncio.open_connection(HOST, port)
        return self

    async def ask(self, method, address=None, **headers):
        self.number += 1
        lines = [f"{method} {address or self.address} RTSP/1.0", f"CSeq: {self.number}"]
        lines += [f"{name}: {value}" for name, value in headers.items()]
        self.writer.write(("\r\n".join(lines) + "\r\n\r\n").encode())
        head = (await self.reader.readuntil(b"\r\n\r\n")).decode()
        length = re.search(r"Content-Length: (\d+)", head)
        body = (await self.reader.readexactly(int(length[1]))).decode() if length else ""
        return int(head.split(" ")[1]), head, body

    async def packet(self):
        mark, channel, length = struct.unpack(">cBH", await self.reader.readexactly(4))
        assert mark == b"$"
        return channel, await self.reader.readexactly(length)


class ServerTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.feed = video.Feed()

        async def find(path):
            return self.feed.join() if path == "word/low" else None

        self.server = rtsp.Server(find)
        await self.server.start()
        self.playing = asyncio.create_task(self.play())
        self.players = []

    async def play(self):
        reader = dvrip.FrameReader()
        while True:
            for part in (key_picture(), sound(), picture(), sound()):
                for frame in reader.feed(part):
                    self.feed.push(frame)
                await asyncio.sleep(0.01)

    async def asyncTearDown(self):
        self.playing.cancel()
        for player in self.players:
            player.writer.close()
        await self.server.stop()

    async def player(self, path="word/low"):
        player = await Player(self.server.address(path)).open()
        self.players.append(player)
        return player

    async def test_it_listens_on_this_machine_only(self):
        self.assertEqual([each.getsockname()[0] for each in self.server._server.sockets], ["127.0.0.1"])

    async def test_a_player_gets_the_description_and_then_both_tracks(self):
        player = await self.player()
        self.assertIn("DESCRIBE", (await player.ask("OPTIONS"))[1])
        status, head, body = await player.ask("DESCRIBE", Accept="application/sdp")
        self.assertEqual(status, 200)
        self.assertIn(f"Content-Base: {player.address}/", head)
        self.assertIn("a=rtpmap:96 H265/90000", body)
        self.assertIn(f"sprop-sps={base64.b64encode(SPS).decode()}", body)
        self.assertIn("a=rtpmap:8 PCMA/8000", body)
        for number in (0, 1):
            channels = f"interleaved={2 * number}-{2 * number + 1}"
            status, head, _ = await player.ask("SETUP", f"{player.address}/trackID={number}",
                                               Transport=f"RTP/AVP/TCP;unicast;{channels}")
            self.assertEqual(status, 200)
            self.assertIn(channels, head)
        self.assertEqual((await player.ask("PLAY"))[0], 200)
        player.writer.write(b"$\x01\x00\x04abcd")                 # what a player reports in between
        seen = [await player.packet() for _ in range(12)]
        self.assertEqual({channel for channel, _ in seen}, {0, 2})
        self.assertEqual({packet[1] & 0x7F for channel, packet in seen if channel == 0}, {96})
        self.assertEqual({packet[1] & 0x7F for channel, packet in seen if channel == 2}, {8})
        self.assertEqual(seen[0][1][12:], VPS)                    # it begins with a key picture

    async def test_an_unknown_address_and_a_transport_it_does_not_have(self):
        self.assertEqual((await (await self.player("word/other")).ask("DESCRIBE"))[0], 404)
        self.assertEqual((await (await self.player("guess/low")).ask("DESCRIBE"))[0], 404)
        player = await self.player()
        await player.ask("DESCRIBE")
        self.assertEqual((await player.ask("SETUP", f"{player.address}/trackID=0",
                                           Transport="RTP/AVP;unicast;client_port=5000-5001"))[0], 461)
        self.assertEqual((await player.ask("PLAY"))[0], 455)
        self.assertEqual((await player.ask("RECORD"))[0], 501)

    async def test_the_player_sees_the_end_and_leaves_the_feed_when_it_goes(self):
        player = await self.player()
        await player.ask("DESCRIBE")
        await player.ask("SETUP", f"{player.address}/trackID=0", Transport="RTP/AVP/TCP;unicast;interleaved=0-1")
        await player.ask("PLAY")
        self.assertEqual(self.feed.viewers, 1)
        self.playing.cancel()
        self.feed.end()
        async with asyncio.timeout(2.0):
            while await player.reader.read(4096):
                pass
            while self.feed.viewers:
                await asyncio.sleep(0.01)

    async def test_a_viewer_that_is_too_slow_goes_on_at_a_key_picture(self):
        await self.feed.ready(1.0)
        viewer = self.feed.join()
        self.playing.cancel()
        for _ in range(video.MAX_WAITING + 5):
            self.feed.push(dvrip.Frame("video", "H265", 0, START + b"\x02\x01x"))
        self.feed.push(dvrip.Frame("video", "H265", 12, START + b"\x26\x01x", key=True))
        _at, frame = await anext(viewer)
        self.assertTrue(frame.key)


class CameraTest(unittest.IsolatedAsyncioTestCase):
    async def test_a_session_ends_when_the_camera_hangs_up(self):
        camera = await FakeCamera().wake()
        session = dvrip.Session(*await dvrip.connect(HOST, 1.0, camera.port))
        await session.login(camera.user, camera.password)
        self.assertTrue(session.alive)
        await camera.sleep()
        async with asyncio.timeout(2.0):
            await session.ended()
        with self.assertRaises(dvrip.ProtocolError):
            await session.picture()
        await session.close()


if __name__ == "__main__":
    unittest.main()
