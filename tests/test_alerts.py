"""Calendar reminders, news with a gesture, and the bar. No robot, no WirePod and no Claude."""
import datetime
import os
import threading
import time
import types
import unittest
from unittest import mock

from setup_app import APP  # first, because it decides which copy the rest comes from

import vector_alerts
import vector_bar
import vector_body
import vector_claude_bridge as bridge
import vector_extras
import vector_modes
import vector_research
import vector_skills
import vector_work


def quiet(*args):
    pass


def now():
    return datetime.datetime.now().astimezone()


def minutes(count):
    return datetime.timedelta(minutes=count)


class Reminders(unittest.TestCase):
    def setUp(self):
        self.he, self.told, self.night = vector_alerts.Reminders(), [], False
        self.answers = []  # what tell() returns, and True after that

        def tell(text, gesture, **more):
            self.told.append((text(), gesture, more))
            return self.answers.pop(0) if self.answers else True
        self.touches = []
        self.he.vector = types.SimpleNamespace(night=lambda: self.night, log=quiet, tell=tell, say=mock.Mock(),
                                               touched=lambda seconds: self.touches.pop(0) if self.touches else False)

    def test_five_minutes_before(self):
        start = now()
        self.he.coming = [(start + minutes(at), str(at)) for at in (-1, 0, 4, 5, 6)]
        self.assertEqual([what for _, what in self.he.due(start)], ["4", "5"])
        self.assertEqual(self.he.due(start), [])  # each one once
        self.assertEqual([what for _, what in self.he.due(start + minutes(1))], ["6"])

    def test_not_in_his_sleeping_hours(self):
        self.he.coming, self.night = [(now() + minutes(4), "early shift")], True
        self.assertEqual(self.he.due(now()), [])
        self.he.remind(now() + minutes(4), "early shift")
        self.assertEqual(self.told, [])
        self.night = False  # it is still to come when he gets up
        self.assertEqual(len(self.he.due(now())), 1)

    def test_until_a_touch(self):
        self.touches = [False, True]
        with mock.patch.object(vector_alerts, "AGAIN_SECONDS", 6):
            self.he.remind(now() + minutes(5), "Supervision")
        self.assertEqual([text for text, _, _ in self.told], ["Supervision starts in 5 minutes."] * 2)
        self.assertEqual({(gesture, more["kind"]) for _, gesture, more in self.told}, {("alert", "event")})
        self.he.vector.say.assert_called_once()

    def test_a_touch_while_he_speaks(self):
        self.answers = ["dismissed"]
        self.he.remind(now() + minutes(1), "Supervision")
        self.assertEqual([text for text, _, _ in self.told], ["Supervision starts in 1 minute."])

    def test_until_stand_down(self):
        self.he.vector.touched = lambda seconds: setattr(self.he, "stood_down", time.monotonic())
        self.he.remind(now() + minutes(5), "Supervision")
        self.assertEqual(len(self.told), 1)

    def test_until_it_starts(self):
        self.he.vector.touched = lambda seconds: time.sleep(seconds)
        with mock.patch.object(vector_alerts, "AGAIN_SECONDS", 0.1):
            self.he.remind(now() + datetime.timedelta(seconds=0.35), "Supervision")
        self.assertIn(len(self.told), (2, 3, 4))

    def test_nothing_private_out_loud(self):
        for what in "patient john smith has chest pain", "call 943 476 5919", "":
            self.told.clear()
            self.answers = ["dismissed"]
            self.he.remind(now() + minutes(5), what)
            self.assertEqual(self.told[0][0], "Something in your calendar starts in 5 minutes.")

    def test_calendar_times(self):
        data = (b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\n"
                b"BEGIN:VEVENT\r\nUID:1\r\nDTSTART:20260105T093000Z\r\nDTEND:20260105T100000Z\r\nRRULE:FREQ=DAILY\r\nSUMMARY:Clinic\r\nEND:VEVENT\r\n"
                b"BEGIN:VEVENT\r\nUID:2\r\nDTSTART;VALUE=DATE:20260105\r\nRRULE:FREQ=DAILY\r\nSUMMARY:Leave\r\nEND:VEVENT\r\n"
                b"END:VCALENDAR\r\n")
        with mock.patch.object(vector_extras, "download", return_value=data):
            found = vector_extras.events("webcal://x")
            self.assertEqual([(what, all_day) for _, what, all_day in found], [("Leave", True), ("Clinic", False)])
            self.assertIsNotNone(found[1][0].tzinfo)
            self.assertIn("all day: Leave", vector_extras.calendar("webcal://x"))


class Tell(unittest.TestCase):
    """vector.tell(): the news with a gesture if he can be had, and without it otherwise."""

    def setUp(self):
        self.steps = steps = []
        self.free = self.reachable = True
        self.answers = []
        test = self

        class Turn:
            def __init__(self, *args):
                self.lifted = threading.Event()

            def run(self, name, details):
                if not test.reachable:
                    raise vector_body.BodyError("he can't be reached")
                steps.append(name)
                return [{"text": "Battery full"}]

            def close(self):
                steps.append("let go")

        def say(text, wait, within, kind, tries):
            steps.append(text)
            return self.answers.pop(0) if self.answers else True
        for patch in mock.patch.object(vector_body, "Turn", Turn), mock.patch.object(vector_skills, "MODES", vector_modes.Modes()):
            patch.start()
            self.addCleanup(patch.stop)
        self.he = vector_skills.Access("", "", say, lambda seconds: self.free, None, quiet)
        self.he.moves, self.asleep = True, False
        self.he.status = lambda: {"asleep": self.asleep}

    def test_not_while_he_sleeps(self):
        """Taking hold of him wakes him, and then he may leave his charger by himself."""
        self.asleep = True
        self.assertTrue(self.he.tell("Done.", "proclaim"))
        self.assertEqual(self.steps, ["Done."])

    def test_with_a_gesture(self):
        self.answers = ["dismissed"]
        self.assertEqual(self.he.tell("Done.", "proclaim"), "dismissed")
        self.assertEqual(self.steps, ["status", "proclaim", "Done.", "let go"])

    def test_without_one(self):
        self.reachable = False
        self.assertTrue(self.he.tell("Done.", "proclaim"))
        self.assertEqual(self.steps, ["let go", "Done."])
        self.steps.clear()
        self.he.moves, self.reachable = False, True  # body controls are off
        self.assertTrue(self.he.tell("Done.", "proclaim"))
        self.assertEqual(self.steps, ["Done."])

    def test_called_in_the_middle(self):
        self.answers = [False, True]
        self.assertTrue(self.he.tell("Done.", "proclaim"))
        self.assertEqual(self.steps, ["status", "proclaim", "Done.", "let go", "Done."])

    def test_stand_down_is_the_end_of_it(self):
        def say(text, wait, within, kind, tries):
            self.steps.append(text)
            self.he.stand_down()
            return False
        self.he._say = say
        self.assertFalse(self.he.tell("Done.", "proclaim"))
        self.assertEqual(self.steps.count("Done."), 1)

    def test_deep_focus_waits(self):
        vector_skills.MODES.set(vector_modes.DEEP)
        teller = threading.Thread(target=self.he.tell, args=("Done.", "proclaim"), daemon=True)
        teller.start()
        time.sleep(0.2)
        self.assertEqual(self.steps, [])
        self.assertTrue(self.he.tell("It failed.", "droop", kind="analysis"))
        vector_skills.MODES.set(vector_modes.STANDARD)
        teller.join(5)
        self.assertEqual(self.steps[-2:], ["Done.", "let go"])

    def test_not_while_he_says_something_else(self):
        """The gesture came in the middle of the morning report, and the words long after it."""
        other = [True, True, False]
        self.he.speaking = lambda: self.steps.append("waits") or other.pop(0)
        with mock.patch.object(vector_skills.time, "sleep"):
            self.assertTrue(self.he.tell("Done.", "proclaim"))
        self.assertEqual(self.steps, ["waits"] * 3 + ["status", "proclaim", "Done.", "let go"])

    def test_two_at_the_same_moment(self):
        """The words of the second came between the gesture of the first and its words."""
        self.he._one.acquire()
        with mock.patch.object(vector_skills.time, "sleep", lambda seconds: self.steps.append("waits") or self.he._one.release()):
            self.assertTrue(self.he.tell("Done.", "proclaim"))
        self.assertEqual(self.steps, ["waits", "status", "proclaim", "Done.", "let go"])

    def test_words_that_change_while_he_waits(self):
        """The event was four minutes away by the time he said that it was five."""
        self.assertTrue(self.he.tell(lambda: f"After {self.steps[-1]}.", "alert"))
        self.assertEqual(self.steps, ["status", "alert", "After alert.", "let go"])

    def test_touched(self):
        def state(touch=10, status=0):
            return vector_body.pack((2, vector_body.pack((10, vector_body.pack((15, status), (17, vector_body.pack((1, touch))))))))
        for events, touched in (([state()] + [state(500)] * 7, True), ([state(), state(status=8)], True), ([state()] * 9, False),
                                ([state(500)] * 9, False), ([state(status=8)] * 3 + [state()] * 3, False)):
            channel = types.SimpleNamespace(unary_stream=lambda *_: lambda *args, **more: events, close=quiet)
            with mock.patch.object(self.he, "connect", return_value=(channel, ())):
                self.assertEqual(self.he.touched(0.05), touched)


class Gestures(unittest.TestCase):
    def moves(self, name, **state):
        turn = vector_body.Turn("", log=quiet)
        turn.deadline = time.monotonic() + 60
        turn.state = types.SimpleNamespace(**{**dict(at=time.monotonic() + 60, off_ground=False, touched=False, edge=False,
                                                     ahead_mm=None, on_charger=False), **state})
        calls = []

        def start(method, request, timeout):
            calls.append(method)
            return mock.Mock(done=lambda: True, result=lambda timeout=None: b"")
        with mock.patch.object(turn, "_start", start), mock.patch.object(turn, "_leave_charger", lambda: calls.append("leave")):
            self.details = getattr(turn, name)()
        return calls

    def test_bounded(self):
        self.assertEqual(self.moves("proclaim"), ["SetEyeColor", "SetHeadAngle", "SetLiftHeight", "SetLiftHeight"])
        for name in "droop", "alert":
            self.assertEqual(self.moves(name), ["SetEyeColor", "SetHeadAngle"])
        self.assertNotIn("SetLiftHeight", self.moves("proclaim", off_ground=True))

    def test_he_stays_on_his_charger(self):
        """A finished command drove him off his charger with nobody there. He wandered about, and fell."""
        for name in vector_body.GESTURES:
            self.assertEqual(self.moves(name, on_charger=True), ["SetEyeColor", "SetHeadAngle"])

    def test_not_for_claude(self):
        question = bridge.Question("droop", mock.Mock(), quiet)
        for name in vector_body.GESTURES:
            self.assertNotIn(name, vector_body.TOOL_NAMES)
            self.assertTrue(question.run(name, {})[1])
        question.turn.run.assert_not_called()


class ComingOver(unittest.TestCase):
    def test_not_off_his_charger(self):
        for on_charger in True, False:
            desk, said = vector_work.Desk(), []
            state = {"held": False, "touched": False, "asleep": False, "on_charger": on_charger}
            desk.vector, desk.say, desk.log = mock.Mock(status=lambda: state), said.append, quiet
            with mock.patch.object(desk, "_come") as come:
                desk._come_and_tell("Done.")
            self.assertEqual((come.called, said), (not on_charger, ["Done."]))


class Running(unittest.TestCase):
    def test_vector_run_shows_that_it_is_at_work(self):
        os.makedirs(vector_research.RUNNING, exist_ok=True)
        self.assertFalse(vector_research.at_work())
        with vector_research.shown("a"):
            end = time.monotonic() + 5
            while not vector_research.at_work() and time.monotonic() < end:
                time.sleep(0.01)
            self.assertTrue(vector_research.at_work())
        self.assertFalse(vector_research.at_work())
        left = os.path.join(vector_research.RUNNING, "left")  # its window was closed
        with open(left, "w", encoding="utf-8"):
            pass
        os.utime(left, (time.time() - 120,) * 2)
        self.assertFalse(vector_research.at_work())
        os.remove(left)

    def test_its_result_decides_the_gesture(self):
        for code, gesture in (0, "proclaim"), (1, "droop"):
            path = os.path.join(APP, "run.json")
            with open(path, "w", encoding="utf-8") as out:
                out.write('{"name": "cohort", "code": %d, "seconds": 90, "at": "Monday 10:00", "summary": ""}' % code)
            vector = mock.Mock()
            os.makedirs(vector_research.FOLDER, exist_ok=True)
            with mock.patch.object(vector_research, "VECTOR", vector):
                vector_research.take_in(path)
            self.assertEqual((vector.tell.call_args[0][1], vector.tell.call_args[1]), (gesture, {"kind": "analysis"}))

    def test_bar(self):
        """It is there while something runs, and isn't tried for ever if the screen can't show it."""
        bar, script = vector_alerts.Bar(), os.path.join(APP, "stand_in.py")
        with open(script, "w", encoding="utf-8") as out:
            out.write("import sys\nsys.stdin.read()\n")
        with mock.patch.object(vector_alerts, "BAR", script):
            bar.follow(False)
            self.assertIsNone(bar.process)
            bar.follow(True)
            process = bar.process
            bar.follow(True)
            self.assertIs(bar.process, process)
            self.assertIsNone(process.poll())
            bar.follow(False)
            self.assertEqual(process.wait(10), 0)
            with open(script, "w", encoding="utf-8") as out:
                out.write("raise SystemExit(1)\n")
            bar.follow(True)
            bar.process.wait(10)
            bar.process.stdin.close()
            bar.follow(True)
            bar.follow(True)
            self.assertIsNone(bar.process)
            bar.follow(False)
            bar.follow(True)
            self.assertIsNotNone(bar.process)
            bar.process.wait(10)
            bar.process.stdin.close()

    def test_colours(self):
        self.assertEqual(vector_bar.colour(0), "#3c000a")
        self.assertEqual(vector_bar.colour(vector_bar.PERIOD / 2), "#dc143c")


if __name__ == "__main__":
    unittest.main()
