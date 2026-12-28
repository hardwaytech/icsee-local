"""The watch of a sleeping camera, against a stand-in on localhost that sleeps and wakes.

    python3 -m unittest tests.protocol.test_watcher
"""

import asyncio
import importlib
import unittest
from unittest.mock import patch

from tests.fake_camera import FIRMWARE, HOST, MODEL, OTHER_SERIAL, PASSWORD, SERIAL, USER, FakeCamera

dvrip = importlib.import_module("icsee_local.dvrip")
watcher = importlib.import_module("icsee_local.watcher")

# The waits of the real thing, made short.
QUICK = {"PROBE_TIMEOUT": 0.2, "PROBE_EVERY": 0.02, "WAKE_GAP": 0.15, "ALARM_WAIT": 0.3, "LINGER": 0.1,
         "FEED_LINGER": 0.1, "SAME_ALARM": 0.05, "LATE_PICTURE": 1.0}


class SteadyTest(unittest.TestCase):
    """What is shown after each of these readings, one per wake-up."""

    def check(self, readings, shown):
        steady = watcher.Steady()
        self.assertEqual([steady.read(percent) for percent in readings], shown)

    def test_one_reading_is_not_enough(self):
        self.check([74, 74], [None, 74])

    def test_an_odd_reading_is_never_shown(self):
        self.check([74, 74, 51, 74, 73, 100, 74], [None, 74, 74, 74, 74, 74, 74])

    def test_not_even_when_it_is_the_first(self):
        self.check([51, 74, 74], [None, None, 74])

    def test_a_change_soon_after_an_odd_reading_has_to_be_confirmed_too(self):
        self.check([74, 74, 51, 74, 60, 60], [None, 74, 74, 74, 74, 60])
        self.check([74, 74, 51, 60, 60], [None, 74, 74, 74, 60])

    def test_a_number_that_goes_back_and_forth_stands_still(self):
        self.check([74, 73, 74, 73, 74, 73, 73, 74], [None, 73, 73, 73, 73, 73, 73, 73])

    def test_a_change_by_one_is_shown_when_it_stays(self):
        self.check([74, 74, 73, 73, 73], [None, 74, 74, 74, 73])

    def test_a_jump_is_shown_at_the_second_reading(self):
        self.check([40, 40, 40, 90, 91], [None, 40, 40, 40, 90])

    def test_a_battery_that_runs_down_fast_is_followed_one_reading_behind(self):
        self.check([50, 42, 34, 26, 18, 10], [None, None, 42, 34, 26, 18])

    def test_two_readings_of_one_wake_up_are_one(self):
        steady = watcher.Steady()
        steady.read(51)
        self.assertIsNone(steady.read(51, again=True))
        self.assertIsNone(steady.read(74, again=True))
        self.assertEqual(steady.read(74), 74)


class WatchTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.cameras, self.watches, self.motions = [], [], []
        self.shown = []                                # at each motion, whether its picture was there already
        for name, value in QUICK.items():
            self.change(name, value)

    async def asyncTearDown(self):
        for watch in self.watches:
            await watch.stop()
        for camera in self.cameras:
            await camera.sleep()

    def change(self, name, value, module=watcher):
        patcher = patch.object(module, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def camera(self, awake=False, **options):
        """A camera that was awake once, so that its port is known, and sleeps unless `awake`."""
        camera = await FakeCamera(**options).wake()
        self.cameras.append(camera)
        self.change("PORT", camera.port, dvrip)
        if not awake:
            await camera.sleep()
        return camera

    def watch(self, password=PASSWORD, serial=SERIAL):
        def moved():
            self.motions.append(watch.alarm)
            self.shown.append(watch.motion_picture is not None)

        watch = watcher.Watch(watcher.Camera("porch", HOST, USER, password, serial), lambda: None, moved)
        self.watches.append(watch)
        watch.start()
        return watch

    async def until(self, condition, seconds=3.0):
        async with asyncio.timeout(seconds):
            while not condition():
                await asyncio.sleep(0.01)

    # ------------------------------------------------------------ a wake-up

    async def test_a_sleeping_camera_is_left_asleep(self):
        await self.camera()
        watch = self.watch()
        await asyncio.sleep(0.2)
        self.assertFalse(watch.awake)
        self.assertIsNone(watch.last_wake)

    async def test_a_sleeping_camera_is_tried_again_as_soon_as_a_try_is_given_up(self):
        tries = []

        async def no_answer(_host, timeout):
            tries.append(timeout)
            await asyncio.sleep(timeout)

        self.change("PROBE_TIMEOUT", 0.1)
        self.change("PROBE_EVERY", 0.1)
        self.change("connect", no_answer, dvrip)
        self.watch()
        await asyncio.sleep(1.0)
        self.assertGreaterEqual(len(tries), 8)          # with a pause as long as a try there would be 5

    async def test_the_picture_is_asked_for_right_after_the_login_and_is_there_when_the_motion_is_told(self):
        camera = await self.camera(alarm=None)
        watch = self.watch()
        await camera.wake()
        await self.until(lambda: self.motions and camera.held == 0)
        self.assertEqual([message for message, _request in camera.asked[:4]],
                         [dvrip.LOGIN, dvrip.PICTURE, dvrip.SYSTEM_INFO, dvrip.ALARM_SUBSCRIBE])
        self.assertEqual((self.shown, camera.pictures_taken), ([True], 1))
        self.assertTrue(watch.picture.data.startswith(b"\xff\xd8"))

    async def test_a_picture_that_does_not_come_does_not_hold_the_motion_back(self):
        self.change("FIRST_PICTURE", 0.1)
        camera = await self.camera(alarm=None, answer_picture=False)
        watch = self.watch()
        began = asyncio.get_running_loop().time()
        await camera.wake()
        await self.until(lambda: self.motions)
        self.assertLess(asyncio.get_running_loop().time() - began, 1.0)
        self.assertEqual((self.shown, watch.picture, watch.motion_picture), ([False], None, None))

    async def test_a_picture_that_comes_late_is_there_when_the_motion_is_told(self):
        """Over a weak Wi-Fi link a picture takes seconds, and the answers behind it wait for it."""
        self.change("FIRST_PICTURE", 0.1)
        self.change("ANSWER_TIMEOUT", 0.15, dvrip)
        camera = await self.camera(alarm=None, picture_takes=0.4)
        watch = self.watch()
        await camera.wake()
        await self.until(lambda: self.motions and camera.held == 0)
        self.assertEqual((self.motions, self.shown), ([watcher.WAKE_UP], [True]))
        self.assertIs(watch.picture, watch.motion_picture)
        self.assertEqual((camera.logins, camera.pictures_taken), (1, 1))

    async def test_a_picture_that_comes_after_the_motion_was_told_is_waited_for_and_shown(self):
        self.change("FIRST_PICTURE", 0.1)
        camera = await self.camera(alarm=None, picture_takes=0.6, in_turn=False)      # later than ALARM_WAIT
        watch = self.watch()
        await camera.wake()
        await self.until(lambda: self.motions)
        self.assertEqual((self.shown, watch.motion_picture), ([False], None))
        await self.until(lambda: watch.motion_picture)
        self.assertIs(watch.picture, watch.motion_picture)
        began = asyncio.get_running_loop().time()
        await self.until(lambda: camera.held == 0)
        self.assertLess(asyncio.get_running_loop().time() - began, 0.3)                # and then it is let go at once
        self.assertEqual((self.motions, camera.logins), ([watcher.WAKE_UP], 1))

    async def test_a_picture_that_never_comes_is_not_waited_for_without_a_limit(self):
        self.change("FIRST_PICTURE", 0.1)
        self.change("LATE_PICTURE", 0.5)
        camera = await self.camera(alarm=None, answer_picture=False)
        self.watch()
        began = asyncio.get_running_loop().time()
        await camera.wake()
        await self.until(lambda: self.motions and camera.held == 0)
        self.assertLess(asyncio.get_running_loop().time() - began, 0.9)

    async def test_a_late_picture_of_another_camera_is_thrown_away(self):
        self.change("FIRST_PICTURE", 0.1)
        camera = await self.camera(serial=OTHER_SERIAL, picture_takes=0.3)
        watch = self.watch()
        await camera.wake()
        await self.until(lambda: watch.problem and camera.held == 0)
        self.assertEqual((self.motions, watch.picture, watch.motion_picture), ([], None, None))

    async def test_a_late_picture_somebody_asked_for_is_not_the_one_of_the_motion(self):
        self.change("ANSWER_TIMEOUT", 0.1, dvrip)
        camera = await self.camera(alarm=None)
        watch = self.watch()
        watch.set_keep_awake(True)
        await camera.wake()
        await self.until(lambda: watch._hold)
        of_motion, camera.picture_takes, camera.in_turn = watch.motion_picture, 0.3, False
        self.change("FRESH", 0.0)
        await watch.current_picture()
        await asyncio.sleep(0.4)
        self.assertEqual(camera.pictures_taken, 2)
        self.assertIs(watch.motion_picture, of_motion)

    async def test_a_wake_up_is_a_motion_although_the_visit_did_not_work(self):
        self.change("ANSWER_TIMEOUT", 0.1, dvrip)
        for silent in ({"answer_login": False}, {"answer_info": False}):
            with self.subTest(silent):
                self.motions.clear()
                camera = await self.camera(**silent)
                watch = self.watch()
                await camera.wake()
                await self.until(lambda: self.motions)
                await asyncio.sleep(0.2)
                self.assertEqual((self.motions, camera.logins), ([watcher.WAKE_UP], 1))      # and it is left alone
                self.assertIsNone(watch.motion_picture)      # nobody said whose picture it is
                await watch.stop()

    async def test_a_wake_up_with_a_motion_is_read_in_one_login_and_the_camera_let_go(self):
        camera = await self.camera()
        watch = self.watch()
        await camera.wake()
        await self.until(lambda: self.motions and watch.battery and watch.picture)
        await self.until(lambda: camera.held == 0)
        self.assertEqual(self.motions, [watcher.WAKE_UP])       # told once: the alarm is about the same motion
        self.assertEqual(watch.alarm, "PIRAlarm")
        self.assertTrue(watch.awake)
        self.assertEqual((watch.battery.percent, watch.battery.charging), (83, True))
        self.assertEqual((watch.about.serial, watch.about.model, watch.about.firmware), (SERIAL, MODEL, FIRMWARE))
        await asyncio.sleep(0.2)
        self.assertEqual(camera.logins, 1)          # still awake, and not logged in to again
        await camera.sleep()
        await self.until(lambda: not watch.awake)

    async def test_a_wake_up_is_a_motion_although_the_camera_sends_no_alarm(self):
        camera = await self.camera(alarm=None)
        watch = self.watch()
        await camera.wake()
        await self.until(lambda: watch.picture and camera.held == 0)
        self.assertEqual((self.motions, watch.alarm), ([watcher.WAKE_UP], watcher.WAKE_UP))
        self.assertIsNotNone(watch.last_motion)
        self.assertIs(watch.motion_picture, watch.picture)
        self.assertEqual(camera.pictures_taken, 1)

    async def test_an_alarm_that_is_no_motion_is_not_told_as_one(self):
        camera = await self.camera(alarm=None)
        watch = self.watch()
        watch.set_keep_awake(True)
        await camera.wake()
        await self.until(lambda: watch._hold)
        camera.move("StorageLowSpace")
        await asyncio.sleep(0.1)
        self.assertEqual(self.motions, [watcher.WAKE_UP])

    async def test_a_camera_that_is_already_awake_and_wanted_did_not_move_again(self):
        camera = await self.camera(alarm=None)
        watch = self.watch()
        await camera.wake()
        await self.until(lambda: watch.picture and camera.held == 0)
        watch.set_keep_awake(True)
        await self.until(lambda: watch._hold)
        self.assertEqual((camera.logins, self.motions), (2, [watcher.WAKE_UP]))

    async def test_every_wake_up_is_a_visit_of_its_own(self):
        camera = await self.camera()
        watch = self.watch()
        for number in (1, 2):
            await camera.wake()
            await self.until(lambda number=number: camera.logins == number and camera.held == 0)
            await camera.sleep()
            await self.until(lambda: not watch.awake)
        self.assertEqual(len(self.motions), 2)

    async def test_a_motion_gets_a_picture_of_its_own(self):
        camera = await self.camera(alarm_after=0.1)
        watch = self.watch()
        await camera.wake()
        await self.until(lambda: watch.motion_picture)
        first = watch.motion_picture
        await self.until(lambda: watch.alarm == "PIRAlarm" and camera.held == 0)
        self.assertEqual(camera.pictures_taken, 2)
        self.assertIsNot(watch.motion_picture, first)

    async def test_a_battery_the_camera_does_not_know_is_not_believed(self):
        camera = await self.camera(percent=15, electable=3)
        watch = self.watch()
        await camera.wake()
        await self.until(lambda: watch.picture and camera.held == 0)
        self.assertIsNone(watch.battery)

    async def test_the_15_percent_a_camera_says_when_it_does_not_know_is_not_believed(self):
        camera = await self.camera(percent=77)
        watch = self.watch()
        await camera.wake()
        await self.until(lambda: watch.battery and camera.held == 0)
        await camera.sleep()
        await self.until(lambda: not watch.awake)
        camera.percent, camera.electable = 15, 0
        await camera.wake()
        await self.until(lambda: camera.pictures_taken >= 3 and camera.held == 0)
        self.assertEqual((watch.battery.percent, watch.battery.charging), (77, True))

    async def test_reports_of_one_wake_up_do_not_confirm_each_other(self):
        camera = await self.camera(percent=51)
        watch = self.watch()
        watch.set_keep_awake(True)
        await camera.wake()
        await self.until(lambda: watch._hold and watch.battery)
        camera.tell_battery()
        await asyncio.sleep(0.05)
        self.assertIsNone(watch.percent)
        watch.set_keep_awake(False)
        await self.until(lambda: camera.held == 0)
        await camera.sleep()
        await self.until(lambda: not watch.awake)
        await camera.wake()
        await self.until(lambda: watch.percent == 51)

    async def test_a_battery_told_in_the_answer_itself_is_read_too(self):
        camera = await self.camera(report_in_answer=True, percent=64, electable=2)
        watch = self.watch()
        await camera.wake()
        await self.until(lambda: watch.battery)
        self.assertEqual((watch.battery.percent, watch.battery.charging), (64, False))

    async def test_a_camera_that_gives_no_picture_and_no_battery_still_tells_its_motion(self):
        self.change("ANSWER_TIMEOUT", 0.1, dvrip)
        camera = await self.camera(pictures=False, answer_report=False, alarm_after=0.02)
        watch = self.watch()
        await camera.wake()
        await self.until(lambda: self.motions)
        self.assertIsNone(watch.picture)

    # ------------------------------------------------------------ logins

    async def test_a_refused_login_is_sent_once_and_never_again(self):
        camera = await self.camera()
        watch = self.watch(password="made-up-wrong-one")
        for _ in range(3):
            await camera.wake()
            await self.until(lambda: watch.awake)
            await asyncio.sleep(0.1)
            await camera.sleep()
            await self.until(lambda: not watch.awake)
        watch.set_keep_awake(True)
        await camera.wake()
        await self.until(lambda: watch.awake)
        self.assertIsNone(await watch.video("low"))
        await asyncio.sleep(0.1)
        self.assertEqual((camera.logins, camera.refused, watch.problem), (1, 1, watcher.REFUSED))

    async def test_another_camera_at_the_address_is_left_alone(self):
        camera = await self.camera(serial=OTHER_SERIAL)
        watch = self.watch()
        await camera.wake()
        await self.until(lambda: watch.problem)
        self.assertEqual(watch.problem, watcher.OTHER_CAMERA)
        await camera.sleep()
        await self.until(lambda: not watch.awake)
        await camera.wake()
        await self.until(lambda: watch.awake)
        await asyncio.sleep(0.1)
        self.assertEqual((camera.logins, self.motions, watch.picture), (1, [], None))      # its picture is not shown

    async def test_after_three_logins_that_did_not_work_there_is_a_pause(self):
        camera = await self.camera(login_code=101)
        watch = self.watch()
        with self.assertLogs("icsee_local.watcher", "WARNING"):
            for _ in range(5):
                await camera.wake()
                await self.until(lambda: watch.awake)
                await asyncio.sleep(0.05)
                await camera.sleep()
                await self.until(lambda: not watch.awake)
        self.assertEqual(camera.logins, watcher.MAX_FAILURES)

    async def test_the_password_is_neither_sent_nor_shown(self):
        camera = await self.camera()
        watch = self.watch()
        await camera.wake()
        await self.until(lambda: camera.logins)
        self.assertNotIn(PASSWORD.encode(), camera.raw)
        self.assertNotIn(PASSWORD, repr(watch.camera))

    # ------------------------------------------------------------ kept awake

    async def test_keep_awake_holds_the_camera_from_its_next_wake_up_until_it_is_turned_off(self):
        camera = await self.camera()
        watch = self.watch()
        watch.set_keep_awake(True)
        await camera.wake()
        await self.until(lambda: watch._hold)
        await asyncio.sleep(0.3)
        self.assertEqual((camera.held, camera.logins), (1, 1))
        watch.set_keep_awake(False)
        await self.until(lambda: camera.held == 0)

    async def test_a_motion_while_the_camera_is_held_is_told(self):
        self.change("SAME_ALARM", 0.0)
        camera = await self.camera(alarm=None)
        watch = self.watch()
        watch.set_keep_awake(True)
        await camera.wake()
        await self.until(lambda: watch._hold)
        camera.move("HumanDetect")
        await self.until(lambda: self.motions == [watcher.WAKE_UP, "HumanDetect"])

    async def test_one_alarm_told_twice_in_a_row_is_one_motion(self):
        self.change("SAME_ALARM", 0.2)
        camera = await self.camera(alarm=None)
        watch = self.watch()
        watch.set_keep_awake(True)
        await camera.wake()
        await self.until(lambda: watch._hold)
        camera.move()
        camera.move()
        await self.until(lambda: len(self.motions) == 2)
        await asyncio.sleep(0.25)
        self.assertEqual(self.motions, [watcher.WAKE_UP, "PIRAlarm"])
        camera.move()
        await self.until(lambda: len(self.motions) == 3)

    async def test_a_camera_is_let_go_after_the_limit_and_left_alone_until_it_slept(self):
        self.change("HOLD_LIMIT", 0.3)
        camera = await self.camera()
        watch = self.watch()
        watch.set_keep_awake(True)
        await camera.wake()
        await self.until(lambda: watch.resting)
        await self.until(lambda: camera.held == 0)
        self.assertFalse(watch.keep_awake)
        self.assertIsNone(await watch.video("low"))
        await camera.sleep()
        await self.until(lambda: not watch.awake)
        self.assertFalse(watch.resting)

    async def test_someone_who_looks_at_the_pictures_keeps_the_camera_awake_and_gets_new_ones(self):
        self.change("FRESH", 0.0)
        camera = await self.camera(alarm=None)
        watch = self.watch()
        with watch.looking():
            await camera.wake()
            await self.until(lambda: watch._hold)
            first = await watch.current_picture()
            self.assertNotEqual(first, await watch.current_picture())
            self.assertIsNot(watch.motion_picture, watch.picture)      # it moved once, and was looked at after that
        await self.until(lambda: camera.held == 0)

    # ------------------------------------------------------------ video

    async def test_there_is_no_video_of_a_sleeping_camera(self):
        await self.camera()
        self.assertIsNone(await self.watch().video("low"))

    async def test_two_viewers_share_one_connection_and_the_last_one_ends_it(self):
        camera = await self.camera(alarm=None)
        watch = self.watch()
        await camera.wake()
        await self.until(lambda: watch.picture and camera.held == 0)
        first, second = await watch.video("high"), await watch.video("high")
        self.assertIs(first.feed, second.feed)
        self.assertTrue(await first.feed.ready(2.0))
        for viewer in (first, second):
            _at, frame = await anext(viewer)
            self.assertTrue(frame.key)
        self.assertEqual((camera.held, camera.logins), (1, 2))
        first.leave()
        await asyncio.sleep(0.2)
        self.assertEqual(camera.held, 1)
        second.leave()
        await self.until(lambda: camera.held == 0)

    async def test_the_video_plays_although_the_claim_is_answered_with_an_error(self):
        camera = await self.camera(alarm=None, claim_code=103)
        watch = self.watch()
        await camera.wake()
        await self.until(lambda: watch.can_play)
        viewer = await watch.video("high")
        self.assertTrue(await viewer.feed.ready(2.0))
        viewer.leave()

    async def test_a_viewer_is_told_when_the_camera_goes_away(self):
        camera = await self.camera(alarm=None)
        watch = self.watch()
        await camera.wake()
        await self.until(lambda: watch.can_play)
        viewer = await watch.video("low")
        await viewer.feed.ready(2.0)
        await camera.sleep()
        async with asyncio.timeout(2.0):
            async for _ in viewer:
                pass

    async def test_stopping_closes_everything(self):
        camera = await self.camera()
        watch = self.watch()
        watch.set_keep_awake(True)
        await camera.wake()
        await self.until(lambda: watch._hold)
        await watch.video("low")
        await watch.stop()
        await self.until(lambda: camera.held == 0)

    # ------------------------------------------------------------ the first meeting

    async def test_a_new_camera_is_waited_for_and_logged_in_to_once(self):
        camera = await self.camera()
        meeting = asyncio.create_task(watcher.meet(HOST, USER, PASSWORD, 3.0))
        await asyncio.sleep(0.1)
        self.assertFalse(meeting.done())
        await camera.wake()
        met = await meeting
        self.assertEqual((met.about.serial, met.battery.percent), (SERIAL, 83))
        self.assertTrue(met.picture.data.startswith(b"\xff\xd8"))
        self.assertEqual(camera.logins, 1)

    async def test_a_new_camera_that_never_wakes_or_refuses(self):
        camera = await self.camera()
        with self.assertRaises(watcher.NeverWoke):
            await watcher.meet(HOST, USER, PASSWORD, 0.1)
        await camera.wake()
        with self.assertRaises(dvrip.LoginRefused):
            await watcher.meet(HOST, USER, "made-up-wrong-one", 1.0)
        self.assertEqual(camera.logins, 1)


if __name__ == "__main__":
    unittest.main()
