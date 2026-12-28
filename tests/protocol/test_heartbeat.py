"""Waking a camera over its own connection, with a stand-in for the camera's network chip and one for
the maker's server, both on localhost.

    python3 -m unittest tests.protocol.test_heartbeat
"""

import asyncio
import importlib
import unittest
from unittest.mock import patch

from tests.fake_camera import HOST, OTHER_SERIAL, SERIAL, FakeCamera, FakeChip, FakeMaker

dvrip = importlib.import_module("icsee_local.dvrip")
heartbeat = importlib.import_module("icsee_local.heartbeat")
watcher = importlib.import_module("icsee_local.watcher")

PADDED = SERIAL.encode().ljust(16, b"\x00")
KEY = b"@xm0123456789\x00\x00\x00"

QUICK = {"WAKE_ANSWER": 0.2, "GONE_AFTER": 0.3, "RETRY": 0.03, "RETRY_MOST": 0.1}


class MessageTest(unittest.TestCase):
    def test_the_answers_are_byte_for_byte_what_the_makers_server_sends(self):
        """As recorded from a real one, but for the serial number and the key."""
        self.assertEqual(heartbeat.pack(b"M1WQ", KEY), b"M1WQ\x10\x00000000" + KEY + bytes(36))
        self.assertEqual(
            heartbeat.pack(b"M1GP", PADDED + (120).to_bytes(8, "little") + b"Success OK" + bytes(2)),
            b"M1GP\x24\x00000000" + PADDED + b"\x78\x00\x00\x00\x00\x00\x00\x00Success OK" + bytes(6))
        self.assertEqual(heartbeat.pack(b"M1RP", PADDED + bytes(4) + b"Success OK" + bytes(6)),
                         b"M1RP\x24\x00000000" + PADDED + bytes(4) + b"Success OK" + bytes(6))

    def test_messages_come_out_whole_however_they_arrive(self):
        sent = [heartbeat.pack(b"M1GQ", PADDED * 2 + KEY), heartbeat.pack(b"M1RQ", PADDED * 2 + bytes(40)),
                heartbeat.pack(b"M1HB", PADDED + bytes(34), b"0000\x01\x00"), heartbeat.pack(b"M1WQ", KEY)]
        stream = b"".join(sent)
        for cut in (1, 5, 64, 1000):
            reader = heartbeat.Reader()
            got = [message for at in range(0, len(stream), cut) for message in reader.feed(stream[at:at + cut])]
            self.assertEqual([message.raw for message in got], sent)
            self.assertEqual([message.serial for message in got[:3]], [SERIAL] * 3)

    def test_anything_else_is_refused(self):
        for data in (b"GET / HTTP/1.1\r\n", b"X", b"M2GQ", heartbeat.HEADER.pack(b"M1GQ", 5000, b"000000")):
            with self.assertRaises(dvrip.ProtocolError):
                list(heartbeat.Reader().feed(data))

    def test_only_an_address_on_the_internet_is_passed_on_to(self):
        self.assertTrue(heartbeat.usable("8.8.8.8"))
        for address in ("172.16.0.1", "10.0.0.1", "127.0.0.1", "0.0.0.0", "169.254.1.1", "224.0.0.1", "", None,
                        "example.com", "8.8.8.8:80"):
            self.assertFalse(heartbeat.usable(address), address)


class LineTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        for name, value in QUICK.items():
            self.change(name, value)
        self.server, self.changes, self.addresses = heartbeat.Server(0), [], []
        self.line = await self.expect()
        self.chips, self.makers = [], []

    async def asyncTearDown(self):
        for chip in self.chips:
            await chip.close()
        await self.server.stop()
        for maker in self.makers:
            await maker.stop()

    def change(self, name, value, module=heartbeat):
        patcher = patch.object(module, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def expect(self, serial=SERIAL):
        line = heartbeat.Line(serial, "porch")
        line.on_change = lambda: self.changes.append(line.ready)
        line.on_address = self.addresses.append
        await self.server.add(line)
        return line

    async def chip(self, serial=SERIAL, asleep=True, camera=None):
        chip = FakeChip(camera, serial)
        self.chips.append(chip)
        await chip.connect(self.server.port, asleep)
        return chip

    async def maker(self, **options):
        """The maker's server, and its address told to the line."""
        maker = await FakeMaker(**options).start()
        self.makers.append(maker)
        self.change("usable", lambda address: address == HOST)
        self.line.maker_port = maker.port
        self.line.set_address(HOST)
        return maker

    async def until(self, condition, seconds=3.0):
        async with asyncio.timeout(seconds):
            while not condition():
                await asyncio.sleep(0.005)

    # ------------------------------------------------------------ the camera

    async def test_a_camera_that_connects_is_answered_and_can_be_woken(self):
        chip = await self.chip()
        await self.until(lambda: self.line.asleep and len(chip.heard) == 2)
        self.assertEqual([message[:4] for message in chip.heard], [b"M1GP", b"M1RP"])
        self.assertEqual((self.line.ready, self.changes), (True, [True]))
        self.assertTrue(await self.line.wake())
        self.assertEqual((chip.woken, chip.ignored), (1, 0))

    async def test_each_connection_has_its_own_key_and_stays_ready_over_the_change(self):
        chip = await self.chip()
        await self.until(lambda: self.line.asleep)
        for number in (1, 2, 3):
            self.assertTrue(await self.line.wake())
            await self.until(lambda number=number: len(chip.keys) == number + 1 and self.line._key == chip.keys[-1])
            await chip.sleep()
            await self.until(lambda: self.line.asleep)
        self.assertEqual((chip.woken, chip.ignored, self.changes), (3, 0, [True]))

    async def test_a_camera_that_does_not_react_is_told_twice_and_no_more(self):
        chip = await self.chip()
        chip.deaf = True
        await self.until(lambda: self.line.asleep)
        self.assertFalse(await self.line.wake())
        await asyncio.sleep(0.05)
        self.assertEqual([message[:4] for message in chip.heard].count(b"M1WQ"), 2)

    async def test_a_camera_that_is_gone_cannot_be_woken(self):
        self.assertFalse(await self.line.wake())
        chip = await self.chip()
        await self.until(lambda: self.line.ready)
        chip.writer.close()
        await self.until(lambda: self.changes == [True, False])
        self.assertFalse(await self.line.wake())

    async def test_a_silent_camera_is_gone(self):
        self.change("SILENCE", 0.1)
        await self.chip()
        await self.until(lambda: self.changes == [True, False])

    async def test_whoever_is_not_a_camera_to_be_woken_is_let_go_without_an_answer(self):
        self.change("HELLO_TIMEOUT", 0.1)
        maker, other = await self.maker(), OTHER_SERIAL.encode().ljust(16, b"\x00")
        for said in (heartbeat.pack(b"M1GQ", other * 2 + KEY), heartbeat.pack(b"M1HB", PADDED + bytes(34)),
                     heartbeat.pack(b"M1GQ", PADDED), b"GET / HTTP/1.1\r\n\r\n", b""):
            reader, writer = await asyncio.open_connection(HOST, self.server.port)
            writer.write(said)
            self.assertEqual(await asyncio.wait_for(reader.read(), 2), b"")
            writer.close()
        self.assertEqual((self.line.ready, maker.connections), (False, 0))

    async def test_the_port_is_open_only_while_there_is_a_camera_to_wait_for(self):
        other = await self.expect(OTHER_SERIAL)
        await self.server.remove(self.line)
        chip = await self.chip(OTHER_SERIAL)
        await self.until(lambda: other.ready)
        await chip.close()
        await self.server.remove(other)
        with self.assertRaises(OSError):
            await asyncio.open_connection(HOST, self.server.port)
        self.line = await self.expect()                       # and again
        await self.chip()
        await self.until(lambda: self.line.ready)

    async def test_two_cameras_set_up_at_once_share_the_port(self):
        server = heartbeat.Server(0)
        await asyncio.gather(*(server.add(heartbeat.Line(serial, "x")) for serial in (SERIAL, OTHER_SERIAL)))
        self.assertEqual(len(server._lines), 2)
        await server.stop()

    # ------------------------------------------------------------ the maker's server, and the app

    async def test_what_the_camera_says_reaches_the_maker_unchanged(self):
        maker = await self.maker()
        chip = await self.chip()
        await self.until(lambda: maker.connected and b"M1HB" in maker.said)
        chip.say(asleep=True)
        await self.until(lambda: maker.said.count(b"M1HB") == 2)
        key = chip.keys[0]
        self.assertTrue(maker.said.startswith(heartbeat.pack(b"M1GQ", PADDED * 2 + key)))
        self.assertEqual(maker.key, key)
        self.assertEqual([message[:4] for message in chip.heard], [b"M1GP", b"M1RP"])     # answered once, not twice

    async def test_the_maker_is_told_the_rest_once_it_has_answered(self):
        """As the camera itself does it."""
        maker = await self.maker(answers_after=0.1)
        chip = await self.chip()
        await self.until(lambda: maker.said.count(b"M1HB") == 1)
        self.assertEqual(maker.said_first, heartbeat.pack(b"M1GQ", PADDED * 2 + chip.keys[0]))
        self.assertEqual(maker.said.count(b"M1RQ"), 1)

    async def test_the_app_still_wakes_the_camera(self):
        maker = await self.maker()
        chip = await self.chip()
        await self.until(lambda: self.line.asleep and maker.key)
        maker.wake()
        await self.until(lambda: chip.woken == 1)
        self.assertEqual((chip.ignored, self.line.was_told(5.0), self.line.was_told(5.0)), (0, True, False))
        await self.until(lambda: maker.connections == 2 and maker.key == chip.keys[-1])     # the new connection too
        await chip.sleep()
        await self.until(lambda: self.line.asleep)
        maker.wake()
        await self.until(lambda: chip.woken == 2)

    async def test_what_is_not_known_is_passed_on_to_the_camera(self):
        maker = await self.maker()
        chip = await self.chip()
        await self.until(lambda: maker.key)
        maker.send(heartbeat.pack(b"M1ZZ", b"something new"))
        await self.until(lambda: heartbeat.pack(b"M1ZZ", b"something new") in chip.heard)

    async def test_the_camera_can_be_woken_while_the_maker_cannot_be_reached_which_is_tried_again(self):
        maker = await self.maker()
        await maker.stop()
        chip = await self.chip()
        await self.until(lambda: self.line.asleep)
        self.assertTrue(await self.line.wake())
        await maker.start()
        await self.until(lambda: maker.key == chip.keys[-1])

    async def test_a_connection_the_maker_ends_is_made_again_with_the_same_key(self):
        maker = await self.maker()
        chip = await self.chip()
        await self.until(lambda: maker.key)
        maker.key = None
        maker.hang_up()
        await self.until(lambda: maker.key == chip.keys[0])
        self.assertEqual(maker.connections, 2)

    async def test_when_the_camera_is_gone_so_is_the_connection_to_the_maker(self):
        maker = await self.maker()
        chip = await self.chip()
        await self.until(lambda: maker.key)
        chip.writer.close()
        await self.until(lambda: not maker.connected)
        await asyncio.sleep(0.2)
        self.assertEqual(maker.connections, 1)

    async def test_an_address_learned_later_is_told_once_and_used_at_once(self):
        chip = await self.chip()
        await self.until(lambda: self.line.asleep)
        maker = await self.maker()
        await self.until(lambda: maker.key == chip.keys[0])
        self.line.set_address(HOST)
        self.line.set_address("192.0.2.1")
        self.assertEqual(self.addresses, [HOST])

    # ------------------------------------------------------------ the log

    async def test_every_connection_and_every_request_to_wake_a_camera_is_logged(self):
        with self.assertLogs(heartbeat._LOGGER, "INFO") as told:
            maker = await self.maker()
            ours = await self.chip()
            await self.until(lambda: self.line.asleep and maker.key == ours.keys[0])
            maker.wake()
            await self.until(lambda: maker.key == ours.keys[-1] and len(ours.keys) == 2)
            await ours.sleep()
            await self.until(lambda: self.line.asleep)
            await self.line.wake()
            await self.until(lambda: maker.key == ours.keys[-1] and len(ours.keys) == 3)
            other = await self.chip(OTHER_SERIAL)
            await self.until(other.reader.at_eof)
        said = "\n".join(record.getMessage() for record in told.records)
        for line, times in (("Camera porch uses the maker's server 127.0.0.1 now", 1),
                            ("Camera porch connected from 127.0.0.1", 3),
                            ("The iCSee app wakes camera porch, through the maker's server 127.0.0.1", 1),
                            ("Home Assistant wakes camera porch", 1),
                            ("A camera that is not set up to be woken connected from 127.0.0.1, and was let go", 1)):
            self.assertEqual(said.count(line), times, line)
        self.assertNotIn("0a00test", said)
        self.assertNotIn("@xm", said)

    async def test_what_the_router_sends_back_here_is_noticed(self):
        """The router's rule has to be for the camera's traffic only."""
        self.change("usable", lambda _address: True)
        self.line.maker_port = self.server.port
        self.line.set_address(HOST)
        with self.assertLogs(heartbeat._LOGGER, "WARNING") as told:
            chip = await self.chip()
            await self.until(lambda: self.line._echo)
            await asyncio.sleep(0.2)
        self.assertEqual(len(told.records), 1)
        self.assertNotIn(SERIAL, told.output[0])
        self.assertTrue(await self.line.wake())
        self.assertEqual(chip.woken, 1)


class WakingTest(unittest.IsolatedAsyncioTestCase):
    """The watch of a camera that can be woken."""

    async def asyncSetUp(self):
        quick = {"PROBE_TIMEOUT": 0.2, "PROBE_EVERY": 0.02, "WAKE_GAP": 0.15, "ALARM_WAIT": 0.3, "LINGER": 0.1,
                 "FEED_LINGER": 0.1, "SAME_ALARM": 0.05, "WAKE_WAIT": 1.0}
        for module, values in ((heartbeat, QUICK), (watcher, quick)):
            for name, value in values.items():
                self.change(module, name, value)
        self.server, self.motions = heartbeat.Server(0), []
        self.camera = await FakeCamera(alarm=None).wake()
        self.change(dvrip, "PORT", self.camera.port)
        await self.camera.sleep()
        set_up = watcher.Camera("porch", HOST, self.camera.user, self.camera.password, SERIAL)
        self.watch = watcher.Watch(set_up, lambda: None, lambda: self.motions.append(self.watch.alarm))
        self.watch.line = heartbeat.Line(SERIAL, "porch")
        await self.server.add(self.watch.line)
        self.chip = FakeChip(self.camera)
        self.watch.start()

    async def asyncTearDown(self):
        await self.watch.stop()
        await self.chip.close()
        await self.server.stop()
        await self.camera.sleep()

    def change(self, module, name, value):
        patcher = patch.object(module, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def until(self, condition, seconds=3.0):
        async with asyncio.timeout(seconds):
            while not condition():
                await asyncio.sleep(0.005)

    async def asleep(self):
        await self.chip.connect(self.server.port)
        await self.until(lambda: self.watch.line.asleep)

    async def back_to_sleep(self):
        await self.chip.sleep()
        await self.until(lambda: not self.watch.awake)

    async def test_a_camera_that_was_woken_takes_a_picture_and_did_not_move(self):
        await self.asleep()
        self.assertEqual((self.watch.can_wake, self.watch.can_open, self.watch.can_play), (True, True, False))
        self.assertTrue(await self.watch.wake())
        await self.until(lambda: self.watch.picture and self.watch.battery and self.camera.held == 0)
        self.assertEqual((self.motions, self.watch.last_motion, self.watch.motion_picture), ([], None, None))
        self.assertEqual((self.camera.logins, self.chip.woken), (1, 1))

    async def test_the_next_wake_up_is_a_motion_again(self):
        await self.asleep()
        await self.watch.wake()
        await self.until(lambda: self.camera.held == 0 and self.camera.logins)
        await self.back_to_sleep()
        await self.chip.wake()                               # something moves in front of it
        await self.until(lambda: self.motions == [watcher.WAKE_UP])
        self.assertEqual(self.chip.woken, 1)

    async def test_the_picture_of_a_motion_stays_when_the_camera_is_woken(self):
        await self.asleep()
        await self.chip.wake()
        await self.until(lambda: self.motions and self.camera.held == 0)
        kept = self.watch.motion_picture
        self.assertIs(self.watch.picture, kept)
        await self.back_to_sleep()
        await self.watch.wake()
        await self.until(lambda: self.watch.picture is not kept and self.camera.held == 0)
        self.assertIs(self.watch.motion_picture, kept)

    # ------------------------------------------------------------ the camera says when it wakes

    def count_tries(self):
        tries, connect = [], dvrip.connect

        async def counted(host, timeout):
            tries.append(timeout)
            return await connect(host, timeout)

        self.change(dvrip, "connect", counted)
        return tries

    async def test_the_port_of_a_camera_that_says_when_it_wakes_is_left_alone(self):
        await self.asleep()
        await asyncio.sleep(0.05)                            # a try that had begun
        tries = self.count_tries()
        await asyncio.sleep(0.2)
        self.assertEqual(tries, [])
        await self.chip.wake()                               # its port opens a moment later
        await self.until(lambda: self.motions == [watcher.WAKE_UP] and self.camera.held == 0)
        await self.until(lambda: self.watch.line.state)
        self.assertEqual(self.camera.logins, 1)
        tries.clear()
        await asyncio.sleep(0.2)                             # nor while it is awake
        self.assertEqual((tries, self.watch.awake), ([], True))

    async def test_it_is_asleep_as_soon_as_it_says_so(self):
        self.change(watcher, "WAKE_GAP", 5.0)
        await self.asleep()
        await self.chip.wake()
        await self.until(lambda: self.motions and self.camera.held == 0 and self.watch.line._key == self.chip.keys[-1])
        began = asyncio.get_running_loop().time()
        await self.back_to_sleep()
        self.assertLess(asyncio.get_running_loop().time() - began, 1.0)

    async def test_a_camera_that_is_not_connected_is_noticed_by_its_port_as_before(self):
        await self.asleep()
        self.chip.writer.close()                             # Home Assistant or the network was restarted
        await self.until(lambda: self.watch.line.state is None)
        await self.camera.wake()
        await self.until(lambda: self.motions == [watcher.WAKE_UP] and self.camera.held == 0)
        await self.camera.sleep()
        await self.until(lambda: not self.watch.awake)
        await self.asleep()                                  # it connects again, and says it from now on
        await self.chip.wake()
        await self.until(lambda: len(self.motions) == 2)

    async def test_a_wake_up_noticed_by_the_port_is_not_told_again_when_the_camera_connects(self):
        await self.camera.wake()
        await self.until(lambda: self.motions and self.camera.held == 0)
        await self.chip.connect(self.server.port, asleep=False)
        await self.until(lambda: self.watch.line.state)
        await asyncio.sleep(0.3)
        self.assertEqual((self.motions, self.camera.logins), ([watcher.WAKE_UP], 1))

    async def test_keep_awake_holds_a_camera_that_was_visited_already(self):
        await self.asleep()
        await self.chip.wake()
        await self.until(lambda: self.motions and self.camera.held == 0 and self.watch.line.state)
        self.watch.set_keep_awake(True)
        await self.until(lambda: self.watch._hold)
        self.assertEqual(self.motions, [watcher.WAKE_UP])

    # ------------------------------------------------------------ waking it

    async def test_an_alarm_the_camera_sends_after_it_was_woken_is_a_motion(self):
        self.camera.alarm = "PIRAlarm"
        await self.asleep()
        await self.watch.wake()
        await self.until(lambda: self.motions == ["PIRAlarm"])

    async def test_an_awake_camera_is_not_woken(self):
        await self.asleep()
        await self.camera.wake()
        self.chip.say(asleep=False)
        await self.until(lambda: self.watch.awake and not self.watch.line.asleep)
        self.assertTrue(await self.watch.wake())
        self.assertEqual(self.chip.woken, 0)

    async def test_a_camera_that_just_fell_asleep_is_woken_before_its_port_is_given_up(self):
        self.change(watcher, "WAKE_GAP", 5.0)
        await self.asleep()
        await self.watch.wake()
        await self.until(lambda: self.camera.held == 0 and self.camera.logins)
        await self.until(lambda: self.watch.line._key == self.chip.keys[-1])
        await self.chip.sleep()
        await self.until(lambda: self.watch.line.asleep)
        self.assertTrue(self.watch.awake)
        self.assertTrue(await self.watch.wake_for_video())
        self.assertEqual(self.chip.woken, 2)

    async def test_two_who_want_it_awake_wake_it_once(self):
        await self.asleep()
        self.assertEqual(await asyncio.gather(self.watch.wake(), self.watch.wake_for_video()), [True, True])
        self.assertEqual(self.chip.woken, 1)

    async def test_a_camera_that_does_not_wake_is_told_so(self):
        await self.asleep()
        self.chip.deaf = True
        self.assertFalse(await self.watch.wake())

    async def test_without_a_connection_of_the_camera_nothing_can_be_woken(self):
        self.assertEqual((self.watch.can_wake, self.watch.can_open), (False, False))
        self.assertFalse(await self.watch.wake())
        self.assertFalse(await self.watch.wake_for_video())

    async def test_the_video_can_be_opened_once_it_was_woken_for_it(self):
        await self.asleep()
        self.assertTrue(await self.watch.wake_for_video())
        viewer = await self.watch.video("low")
        self.assertIsNotNone(viewer)
        viewer.leave()

    async def test_after_the_limit_opening_the_video_does_not_wake_it_but_the_button_does(self):
        self.change(watcher, "HOLD_LIMIT", 0.3)
        await self.asleep()
        await self.watch.wake_for_video()
        viewer = await self.watch.video("low")
        await self.until(lambda: self.watch.resting)
        viewer.leave()
        await self.back_to_sleep()
        self.assertEqual((self.watch.can_wake, self.watch.can_open), (True, False))
        self.assertFalse(await self.watch.wake_for_video())
        self.assertEqual(self.chip.woken, 1)
        self.assertTrue(await self.watch.wake())
        self.assertTrue(self.watch.can_play)

    async def test_the_pause_after_the_limit_ends(self):
        self.change(watcher, "HOLD_LIMIT", 0.2)
        self.change(watcher, "VIDEO_PAUSE", 0.5)
        await self.asleep()
        self.watch.set_keep_awake(True)
        await self.watch.wake()
        await self.until(lambda: self.watch.resting)
        await self.back_to_sleep()
        self.assertFalse(self.watch.can_open)
        await self.until(lambda: self.watch.can_open)

    async def test_the_makers_server_is_learned_from_the_camera(self):
        told = []
        self.change(heartbeat, "usable", lambda address: address == "203.0.113.5")
        self.change(heartbeat.Line, "_pass_on", lambda _line: None)
        self.watch.line.on_address = told.append
        await self.camera.wake()
        await self.until(lambda: told == ["203.0.113.5"])


if __name__ == "__main__":
    unittest.main()
