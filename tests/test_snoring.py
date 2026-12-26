"""His snoring is muted, and he always gets his volume back. No robot, no WirePod and no Claude."""
import json
import os
import threading
import unittest
from unittest import mock

from setup_app import APP  # first, because it decides which copy the rest comes from

import vector_snore
import vector_voice


class Robot:
    """What Vector does with his volume."""

    def __init__(self, volume=4):
        self.volume, self.off, self.stuck, self.set_to = volume, False, False, []

    def __call__(self, path, what):
        if self.off:
            raise OSError("no answer")
        if path == "/v1/update_settings":
            self.set_to.append(what["settings"]["master_volume"])
            if not self.stuck:
                self.volume = self.set_to[-1]
            return {}
        return {"named_jdocs": [{"doc": {"json_doc": json.dumps({"locale": "en-US", "master_volume": self.volume})}}]}


class Snoring(unittest.TestCase):
    def setUp(self):
        self.robot, self.now, self.lines = Robot(), 1000.0, []
        for patch in (mock.patch.object(vector_snore.time, "monotonic", lambda: self.now),
                      mock.patch.object(vector_snore.time, "sleep", lambda seconds: None)):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(lambda: os.path.exists(vector_snore.SAVED_FILE) and os.remove(vector_snore.SAVED_FILE))
        self.snoring = self.made()

    def made(self, **more):
        snoring = vector_snore.Snoring("", "", self.lines.append, **more)
        snoring._ask = self.robot
        return snoring

    def look(self, minutes, asleep=True):
        """He is looked at once a minute."""
        self.snoring._events = lambda seconds: (each for each in [(None, False), (asleep, False)])
        for _ in range(minutes):
            self.now += 60
            self.snoring._look()

    def follow(self, *events):
        self.snoring._events = lambda seconds: (each for each in events)
        self.snoring._follow()

    def test_muted_after_ten_minutes_and_loud_when_he_wakes(self):
        self.look(10)
        self.assertEqual(self.robot.volume, 4)
        self.look(1)
        self.assertEqual(self.robot.volume, 0)
        self.follow((True, False), (None, False))
        self.assertEqual(self.robot.volume, 0)
        self.follow((True, False), (False, False))
        self.assertEqual(self.robot.volume, 4)
        self.assertFalse(os.path.exists(vector_snore.SAVED_FILE))

    def test_loud_as_soon_as_he_is_called(self):
        self.look(11)
        self.follow((True, False), (None, True))
        self.assertEqual(self.robot.volume, 4)

    def test_nothing_while_he_is_awake(self):
        self.look(60, asleep=False)
        self.assertEqual(self.robot.set_to, [])

    def test_stirring_does_not_bring_the_snoring_back(self):
        self.look(11)
        self.follow((False, False))
        self.look(1, asleep=False)
        self.look(1)
        self.assertEqual(self.robot.volume, 0)

    def test_awake_for_longer_counts_from_the_start(self):
        self.look(11)
        self.follow((False, False))
        self.look(5, asleep=False)
        self.look(10)
        self.assertEqual(self.robot.volume, 4)
        self.look(1)
        self.assertEqual(self.robot.volume, 0)

    def test_heard_when_he_says_something_in_his_sleep(self):
        self.look(11)
        self.snoring.aloud()
        self.assertEqual(self.robot.volume, 4)
        self.follow((True, False))  # it lets go, because he isn't muted any more
        self.look(1)
        self.assertEqual(self.robot.volume, 4)
        self.look(1)
        self.assertEqual(self.robot.volume, 0)

    def test_every_voice_line_asks_for_his_volume_first(self):
        order, connected = [], threading.Event()

        class Channel:
            def unary_stream(self, *more):
                return lambda *args, **named: iter(())

            def stream_stream(self, *more):
                def call(*args, **named):
                    order.append("sound")
                    return iter(())
                return call

            def close(self):
                connected.set()

        with mock.patch.object(vector_voice.vector_body, "open_channel", return_value=(Channel(), ())), \
                mock.patch.object(vector_voice, "aloud", lambda: order.append("volume")):
            line = vector_voice.Line("", "", log=lambda text: None)
            self.assertTrue(line.connected.wait(5))
            line.close()
        self.assertEqual(order, ["volume", "sound"])

    def test_his_volume_comes_back_after_a_restart(self):
        self.look(11)
        self.snoring = self.made()
        self.follow((True, False))
        self.assertEqual(self.robot.volume, 0)
        self.follow((False, False))
        self.assertEqual(self.robot.volume, 4)

    def test_his_volume_comes_back_without_sleeping_hours(self):
        self.look(11)
        self.robot.off = True
        self.snoring = self.made(allowed=False)
        with mock.patch.object(vector_snore.time, "sleep", lambda seconds: setattr(self.robot, "off", False)):
            self.snoring._run()  # ends by itself
        self.assertEqual(self.robot.volume, 4)

    def test_tries_again_when_he_can_not_be_reached(self):
        self.look(11)
        self.robot.off = True
        self.snoring.aloud()
        self.assertTrue(os.path.exists(vector_snore.SAVED_FILE))
        self.robot.off = False
        self.follow((False, False))
        self.assertEqual(self.robot.volume, 4)

    def test_a_volume_changed_in_the_meantime_stays(self):
        self.look(11)
        self.robot.volume = 2
        self.follow((False, False))
        self.assertEqual(self.robot.volume, 2)

    def test_followed_as_soon_as_he_is_muted(self):
        """Or "Hey Vector" could go unnoticed."""
        order = []

        def sleep(seconds):
            order.append("sleep")
            raise SystemExit

        self.snoring._look = lambda: setattr(self.snoring, "usual", 4)
        self.snoring._follow = lambda: order.append("follow")
        with mock.patch.object(vector_snore.time, "sleep", sleep), self.assertRaises(SystemExit):
            self.snoring._run()
        self.assertEqual(order, ["follow", "sleep"])

    def test_left_alone_if_he_was_silent_already(self):
        self.robot.volume = 0
        self.look(20)
        self.follow((False, False))
        self.assertEqual(self.robot.set_to, [])

    def test_a_request_that_reaches_him_late(self):
        """It looked as if he had kept his volume, and then nobody gave it back."""
        self.look(10)
        self.robot.stuck = True
        with self.assertRaises(vector_snore.vector_body.BodyError):
            self.look(1)
        self.robot.stuck, self.robot.volume = False, 0
        self.follow((True, False), (False, False))
        self.assertEqual(self.robot.volume, 4)
        self.assertFalse(self.snoring.usual or os.path.exists(vector_snore.SAVED_FILE))

    def test_tried_again_if_he_kept_his_volume(self):
        """After one request that failed he snored all night."""
        self.look(10)
        self.robot.stuck = True
        with self.assertRaises(vector_snore.vector_body.BodyError):
            self.look(1)
        self.robot.stuck = False

        def asleep(*seconds):
            for passed in seconds:
                self.now += passed
                yield True, False
        self.follow(*[(True, False)] * 3)
        self.assertEqual(self.robot.volume, 4)
        self.snoring._events = lambda seconds: asleep(30, 31, 1, 100)
        self.snoring._follow()
        self.assertEqual(self.robot.set_to, [0, 0])
        self.assertEqual(self.robot.volume, 0)
        self.follow((False, False))
        self.assertEqual(self.robot.volume, 4)

    def test_not_muted_if_he_was_just_needed(self):
        self.look(10)
        volume = self.snoring._volume

        def needed():
            self.snoring.loud_at = self.now
            return volume()

        self.snoring._volume = needed
        self.look(1)
        self.assertEqual(self.robot.set_to, [])

    def test_a_damaged_file_does_not_leave_him_silent(self):
        with open(vector_snore.SAVED_FILE, "w", encoding="utf-8") as out:
            out.write("{")
        self.robot.volume = 0
        self.snoring = self.made()
        self.snoring.aloud()
        self.assertEqual(self.robot.volume, 5)


if __name__ == "__main__":
    unittest.main()
