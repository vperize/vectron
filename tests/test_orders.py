"""Stand down, hibernate, and what a touch or a lift does. No robot, no WirePod and no Claude."""
import datetime
import http.client
import json
import os
import threading
import time
import types
import unittest
from unittest import mock

from setup_app import APP  # first, because it decides which copy the rest comes from

import vector_body
import vector_claude_bridge as bridge
import vector_cube
import vector_learn
import vector_modes
import vector_sight
import vector_skills
import vector_sleep
import vector_sounds
import vector_voice


def quiet(*args):
    pass


def night(hours="22:00-07:00"):
    return vector_sleep.Night(hours, "", "", lambda: False, quiet)


class Orders(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, bridge, "NIGHT", bridge.NIGHT)
        bridge.NIGHT = object()

    def test_only_whole_sentences(self):
        for said, order in {
            "Stand down.": "stand down", "hey vector, stand down please": "stand down", "standdown now": "stand down",
            "Hibernate!": "hibernate", "go into hibernation mode": "hibernate",
            "stand down it": "stand down", "stand down please there": "stand down", "hibernate a": "hibernate",
            "what does stand down mean": None, "do bears hibernate": None, "tell the team to stand down": None, "": None,
            "stand down it is late": None,
        }.items():
            self.assertEqual(bridge.order_in(said), order, said)

    def test_hibernate_needs_sleeping_hours(self):
        bridge.NIGHT = None
        self.assertIsNone(bridge.order_in("hibernate"))
        self.assertEqual(bridge.order_in("stand down"), "stand down")

    def test_everything_stops(self):
        """Also what comes after something that would not stop."""
        news = mock.Mock()
        ended = threading.Event()
        focus = vector_cube.Focus()
        focus.vector = mock.Mock(night=lambda: False)
        focus.start(5)
        with mock.patch.object(bridge, "NEWS", news), mock.patch.object(vector_cube, "FOCUS", focus), mock.patch.multiple(
                vector_sight.PATROL, until=time.monotonic() + 60, ended=ended):
            self.assertIn(next(bridge.obey("stand down")), bridge.STOOD_DOWN)
            self.assertIsNone(focus.until)
            self.assertTrue(ended.is_set())
            news.hush.assert_called_once()
            with mock.patch.object(vector_sight, "stand_down", side_effect=OSError):
                self.assertIn("not everything", next(bridge.obey("stand down")))
            self.assertEqual(news.hush.call_count, 2)


class Asked(unittest.TestCase):
    """The same through the server."""

    def ask(self, words):
        """Asks through the server, where Claude must not be reached. Returns what WirePod gets."""
        server = bridge.Server(("127.0.0.1", 0), bridge.Handler)
        self.addCleanup(setattr, bridge, "PORT", bridge.PORT)
        bridge.PORT = server.server_port
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with mock.patch.object(bridge, "insist", side_effect=AssertionError), mock.patch.object(bridge.Handler, "log_message", quiet):
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            connection.request("POST", "/v1/chat/completions", json.dumps({"model": "haiku", "stream": True, "messages": [
                {"role": "system", "content": "You are Vector."}, {"role": "user", "content": words}]}),
                {"Authorization": "Bearer " + "k" * 32})
            reply = connection.getresponse()
            self.assertEqual(reply.status, 200)
            answer = reply.read()
            connection.close()
        self.assertIn(b"[DONE]", answer)
        return answer

    def test_without_claude(self):
        vector_learn.CHATS.clear()
        with mock.patch.object(bridge, "NEWS", mock.Mock()) as news:
            self.ask("stand down")
            news.hush.assert_called_once()
        self.assertEqual(vector_learn.CHATS, [])

    def test_words_for_whoever_waits(self):
        heard = []
        vector_modes.MODES.expect(lambda words: heard.append(words) or "Noted.", 5)
        self.assertIn(b"Noted.", self.ask("buy milk"))
        self.assertEqual(heard, ["buy milk"])

    def test_stand_down_comes_before_a_note(self):
        vector_modes.MODES.expect(self.fail, 5)
        self.ask("stand down")
        self.assertIsNone(vector_modes.MODES.expected())


class Hibernate(unittest.TestCase):
    def tearDown(self):
        if os.path.exists(vector_sleep.SAVED_FILE):
            os.remove(vector_sleep.SAVED_FILE)

    def at(self, clock, told=None, hours="22:00-07:00"):
        """Say hibernate at that time. Returns when he sleeps, and when he does the night after."""
        class Clock(datetime.datetime):
            moment = datetime.datetime(2026, 12, 26, *map(int, clock.split(":")))

            @classmethod
            def now(cls, zone=None):
                return cls.moment
        self.tearDown()
        with mock.patch.object(vector_sleep.datetime, "datetime", Clock):
            he = night(hours)
            if told:
                he.change("this", *told)
            words = he.hibernate()
            self.assertTrue(he.at_once)
            self.assertTrue(he._time_to_sleep())
            start, end = he.tonight(Clock.moment)
            self.assertEqual(start, Clock.moment)
            self.assertIn(f"{end:%H:%M}", words)
            return f"{end:%d %H:%M}"

    def test_until_morning(self):
        self.assertEqual(self.at("17:30"), "27 07:00")
        self.assertEqual(self.at("23:10"), "27 07:00")
        self.assertEqual(self.at("02:00"), "26 07:00")
        self.assertEqual(self.at("23:10", told=("never",)), "27 07:00")

    def test_a_nap(self):
        self.assertEqual(self.at("09:15"), "26 11:15")

    def test_go_to_sleep_without_a_time(self):
        """Told so at half past one, he was set to sleep until the next morning."""
        for clock, until in ("13:33", "26 15:33"), ("21:00", "27 07:00"), ("02:00", "26 07:00"):
            with mock.patch.object(vector_sleep.Night, "hibernate", lambda he: he.change("this", "now")):
                self.assertEqual(self.at(clock), until)


    def test_new_hours_told_during_a_nap(self):
        """That is more than the end of the nap, so he may not say that nothing else has changed."""
        he = night()
        with mock.patch.object(he, "_sleeping_by_day", lambda now: True):
            self.assertNotIn("nothing else", he.change("every", "23:00"))
            self.assertIn("nothing else", he.change("this", "usual"))

    def test_wake_up_ends_only_the_nap(self):
        """Claude mostly says never for that, and he would have stayed up all night."""
        for clock, told, asleep_from, tonight in (("13:33", ("now",), "never", "26 22:00"), ("13:33", ("now", "07:00"), "never", "26 22:00"),
                                                  ("13:33", ("now",), "usual", "26 22:00"), ("13:33", (), "never", None),
                                                  ("23:10", ("now",), "never", None)):
            class Clock(datetime.datetime):
                moment = datetime.datetime(2026, 12, 26, *map(int, clock.split(":")))

                @classmethod
                def now(cls, zone=None):
                    return cls.moment
            self.tearDown()
            with mock.patch.object(vector_sleep.datetime, "datetime", Clock):
                he = night()
                if told:
                    he.change("this", *told)
                    self.assertTrue(he._time_to_sleep())
                answer = he.change("this", asleep_from)
                self.assertEqual("The nap is over, and nothing else has changed" in answer, bool(told) and tonight is not None, answer)
                self.assertFalse(he._time_to_sleep())
                start = he.tonight(Clock.moment)[0]
                self.assertEqual(start and f"{start:%d %H:%M}", tonight)


class News(unittest.TestCase):
    def sounds(self, **line):
        """line: how it goes when he speaks, such as dismissed=True."""
        self.lines = []

        def make(*args, touch=True):
            made = mock.Mock(broken=False, dismissed=line.get("dismissed", False) and touch, touch=touch)
            made.connected.wait.return_value = True
            made.interrupted.is_set.side_effect = lambda: made.dismissed
            self.lines.append(made)
            return made
        patch = mock.patch.object(vector_voice, "Line", make)
        patch.start()
        self.addCleanup(patch.stop)
        speaker = types.SimpleNamespace(ready=True, say=lambda text: text.encode())
        return vector_sounds.Sounds(speaker, "", "", 100, lambda seconds, at_night=False: True, quiet, remarks=False)

    def pass_on(self, he):
        """Passes on what he may say now. Returns the words."""
        said, tell = [], he._tell
        while True:
            news = he._next()
            if not news:
                return said
            said.append(news["text"])
            tell(news)

    def test_busy_until_all_is_said(self):
        he = self.sounds()
        self.assertFalse(he.busy())
        he.announce("The report.")
        self.assertTrue(he.busy())
        self.pass_on(he)
        self.assertFalse(he.busy())
        he.announce("Later.")
        he.news[0]["not_before"] = time.monotonic() + 60
        self.assertFalse(he.busy())

    def test_a_touch_dismisses(self):
        he = self.sounds(dismissed=True)
        he.announce("The job is done.")
        self.assertEqual(self.pass_on(he), ["The job is done."])
        self.assertEqual([line.touch for line in self.lines], [True, False])  # the news, then that he heard it
        self.assertIn(self.lines[1].play.call_args[0][0].decode(), vector_sounds.DISMISSED)
        self.assertEqual(he.news, [])

    def test_said_in_full(self):
        he = self.sounds()
        he.announce("The job is done.")
        self.pass_on(he)
        self.assertEqual(len(self.lines), 1)

    def test_stand_down_drops_what_waits(self):
        he = self.sounds()
        he.announce("Old news.")
        time.sleep(0.02)
        he.hush()
        time.sleep(0.02)
        he.announce("New news.")
        self.assertEqual(self.pass_on(he), ["New news."])

    def test_deep_focus_holds_news_back(self):
        he = self.sounds()
        modes = vector_modes.Modes()
        with mock.patch.multiple(vector_sounds, MODES=modes):
            for deep in lambda: modes.set(vector_modes.DEEP), lambda: setattr(modes, "session", True):
                deep()
                for kind in "routine", "job", "analysis", "event", "asked":
                    he.announce(kind, kind=kind)
                self.assertEqual(self.pass_on(he), ["analysis", "event", "asked"])
                modes.set(vector_modes.STANDARD)
                modes.session = False
                self.assertEqual(self.pass_on(he), ["routine", "job"])  # not lost

    def test_out_of_reach(self):
        """He is tried again later, and other news doesn't wait for that."""
        he = self.sounds()
        with mock.patch.object(he, "_say", return_value=False):
            he.announce("One.")
            self.assertEqual(self.pass_on(he), ["One."])
        he.announce("Two.")
        self.assertEqual(self.pass_on(he), ["Two."])
        he.news[0]["not_before"] = 0
        self.assertEqual(self.pass_on(he), ["One."])

    def test_whoever_waits_is_told(self):
        he = self.sounds()
        threading.Thread(target=he._pass_on, daemon=True).start()
        self.assertTrue(he.announce("Now.", wait=True))
        he.speaker.ready = False
        self.assertFalse(he.announce("Never.", wait=True, within=0.1))

    def test_only_a_touch_counts_as_one(self):
        def event(touch=0, wake=False):
            if wake:
                return vector_body.pack((2, vector_body.pack((3, vector_body.pack((1, b"\x08\x01"))))))
            return vector_body.pack((2, vector_body.pack((10, vector_body.pack((17, vector_body.pack((1, touch))))))))
        for events, dismissed in (([event(10)] + [event(500)] * 7, True), ([event(10), event(wake=True)], False)):
            line = vector_voice.Line.__new__(vector_voice.Line)
            line.log, line.touch, line.speaking, line.dismissed = quiet, True, True, False
            line.interrupted = threading.Event()
            line.channel = types.SimpleNamespace(unary_stream=lambda *_: lambda *args, **more: events)
            line._watch(())
            self.assertTrue(line.interrupted.is_set())
            self.assertEqual(line.dismissed, dismissed)


class Lifted(unittest.TestCase):
    def test_no_other_move_follows(self):
        turn = vector_body.Turn("", log=quiet)
        turn.deadline = time.monotonic() + 60
        up, down = (types.SimpleNamespace(at=time.monotonic() + 60, off_ground=off, touched=False, edge=False, ahead_mm=None,
                                          on_charger=False) for off in (True, False))
        turn.state, future = down, mock.Mock()
        future.done.return_value = False
        started = []

        def start(*args):
            started.append(args)
            turn.state = up
            return future
        with mock.patch.object(turn, "_start", start), mock.patch.object(turn, "_call") as call:
            self.assertIn("picked up", turn.turn(90))
            self.assertIn(mock.call("StopAllMotors", b"", 2), call.mock_calls)
            turn.state = down  # put down again
            self.assertIn("picked up", turn.move_head(10))
            self.assertIn("picked up", turn.go_to_charger())
        self.assertEqual(len(started), 1)

    def test_he_has_a_word_about_it(self):
        for lifted in True, False:
            said = []
            access = vector_skills.Access("", "", lambda text, wait, within, kind, tries: said.append(text), lambda seconds: True, None, quiet)

            class Turn:
                def __init__(self, *args):
                    self.lifted = threading.Event()

                def run(self, *args):
                    return [{"text": "Battery full"}]

                def close(self):
                    pass
            with mock.patch.object(vector_body, "Turn", Turn), access.body() as body:
                if lifted:
                    body.lifted.set()
            self.assertEqual(len(said), lifted)


if __name__ == "__main__":
    unittest.main()
