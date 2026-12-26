"""His cube: modes, lights, and what a tap does. No robot, no WirePod and no Claude."""
import os
import tempfile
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
import vector_work
from vector_modes import CAPTURE, DEEP, STANDARD


class Cube(unittest.TestCase):
    def setUp(self):
        self.modes, self.said, self.calls = vector_modes.Modes(), [], []
        for module in vector_cube, vector_modes:
            patch = mock.patch.object(module, "MODES", self.modes)
            patch.start()
            self.addCleanup(patch.stop)
        vector = types.SimpleNamespace(free=lambda seconds: True, night=lambda: False, log=lambda text: None,
                                       say=lambda text, within=None, kind="routine": self.said.append((text, kind)))
        self.focus = vector_cube.Focus()
        self.he = vector_cube.Remote(self.focus)
        self.he.vector = self.focus.vector = vector
        patch = mock.patch.object(self.he, "_call", lambda channel, auth, method, request=b"", seconds=5: (
            self.calls.append((method, request)), {2: 1, 3: 7})[1])
        patch.start()
        self.addCleanup(patch.stop)

    def lie_on(self, side, now=100.0):
        self.he.side, self.he.turned_at = side, now
        self.he._turned(now + vector_cube.STILL_SECONDS + 0.1)

    def test_the_side_sets_the_mode(self):
        for side, mode in (5, DEEP), (6, STANDARD), (1, CAPTURE), (4, CAPTURE), (5, DEEP):
            self.lie_on(side)
            self.assertEqual(self.modes.mode, mode)
        self.assertEqual(len(self.said), 4)  # from one side to the other changes nothing
        self.assertEqual({kind for _, kind in self.said}, {"asked"})  # or deep focus would hold it back

    def test_only_once_it_lies_still(self):
        self.he.side, self.he.turned_at = 5, 100.0
        self.he._turned(100.5)
        self.he.moving_since = 100.4
        self.he._turned(101.5)
        self.assertEqual(self.modes.mode, STANDARD)
        self.he.moving_since = None
        self.he._turned(101.6)
        self.assertEqual(self.modes.mode, DEEP)

    def test_events(self):
        def event(kind, message=b""):
            return vector_body.pack((2, vector_body.pack((7, vector_body.pack((kind, message))))))
        turned = vector_body.pack((1, 5), (2, 7), (3, 5))
        channel = types.SimpleNamespace(unary_stream=lambda *_: lambda *args, **more: [event(6), event(6), event(5, turned), event(6)])
        self.he._listen(channel, ())
        self.assertEqual((self.he.side, self.he.taps), (5, 1))  # a knock while it is turned is no tap

    def lights(self):
        """(colour, whether it pulses) of the last call."""
        fields = vector_body.unpack([request for method, request in self.calls if method == "SetCubeLights"][-1])
        self.assertEqual((fields[1], fields[12]), (7, 1))
        for number in range(2, 9):  # four numbers each, of which only the last byte is below 128
            self.assertEqual(sum(byte < 128 for byte in fields[number]), 4, number)
        return next(colour for colour in (*vector_cube.COLOURS.values(), 0) if fields[2] == vector_body.varint(colour) * 4), (
            fields[3] != fields[2])

    def test_lights(self):
        self.he.cube, crimson, amber = 7, vector_cube.COLOURS[DEEP], vector_cube.COLOURS[STANDARD]
        self.lie_on(5)
        now = 102.0
        self.he._shine(now, None, ())
        self.assertEqual(self.lights(), (crimson, False))
        now += vector_cube.SHOW_SECONDS
        self.he._shine(now, None, ())
        self.assertEqual(self.lights(), (0, False))  # out, to spare the battery
        self.he.ready = "job-1"
        self.he._shine(now, None, ())
        self.assertEqual(self.lights(), (amber, True))  # also in deep focus, where he says nothing
        before = len(self.calls)
        self.he._shine(now + 1, None, ())
        self.assertEqual(len(self.calls), before)
        self.he.seen = "job-1"
        self.he._shine(now + 2, None, ())
        self.assertEqual(self.lights(), (0, False))

    def test_a_tap_shows_the_changes_and_saves_nothing(self):
        """The real window is not opened, but everything up to there is what runs."""
        job = {"id": "2026-01-01-000000", "round": 1, "state": "done", "approval": "waiting", "headline": "", "rounds": ["x"]}
        with mock.patch.object(vector_work.DESK, "latest", return_value=job), mock.patch.object(
                vector_work.DESK, "_to_front", return_value=False), mock.patch.object(
                vector_work.DESK, "_open_window") as window, mock.patch.object(vector_work, "put_in_place") as save, mock.patch.object(
                vector_work, "approve") as approve:
            self.he.ready = vector_work.waiting()
            self.he._act(1, None, ())
            window.assert_called_once()
            self.assertIn("Only your click", self.said[0][0])
            self.he._act(1, None, ())  # shown already, so this is an ordinary tap again
            window.assert_called_once()
            save.assert_not_called()
            approve.assert_not_called()
            self.assertEqual(job["approval"], "waiting")

    def test_what_waits(self):
        for state, approval, waits in ("done", "waiting", True), ("running", "waiting", False), ("done", "saved", False):
            with mock.patch.object(vector_work.DESK, "latest", return_value={
                    "id": "a", "round": 2, "state": state, "approval": approval}):
                self.assertEqual(vector_work.waiting(), "a-2" if waits else None)

    def test_one_tap_in_each_mode(self):
        with mock.patch.object(vector_work, "read_note_file", return_value="- [ ] call the bank\n"):
            self.he._act(1, None, ())
        self.assertIn("call the bank", self.said[-1][0])
        self.modes.set(DEEP)
        self.he._act(1, None, ())
        self.assertIn("Deep focus, for 0 minutes", self.said[-1][0])
        self.modes.set(CAPTURE)
        self.he.ready = "job-1"  # a note comes first in this mode
        self.he._act(1, None, ())
        self.assertIn(("AppIntent", vector_body.pack((1, b"knowledge_question"))), self.calls)
        self.assertIs(self.modes.expected(), vector_cube.take_down)
        self.assertIsNone(self.modes.expected())
        self.he._act(3, None, ())
        self.assertIsNone(self.modes.expected())  # three taps are for Claude

    def test_a_focus_session_is_deep_focus_too(self):
        self.he._act(2, None, ())
        self.assertFalse(self.modes.allows("routine"))
        self.assertTrue(self.modes.allows("event"))
        self.he._act(2, None, ())
        self.assertTrue(self.modes.allows("routine"))

    def test_back_to_standard_when_it_ends(self):
        self.modes.set(DEEP)
        self.he.until, off = time.monotonic() + 60, threading.Event()
        off.set()
        with mock.patch.object(self.he, "_listen"):
            self.he._run(mock.Mock(), (), off)
        self.assertEqual(self.modes.mode, STANDARD)
        self.assertEqual([method for method, _ in self.calls], ["SetCubeLights", "DisconnectCube"])


class Note(unittest.TestCase):
    def setUp(self):
        folder = tempfile.mkdtemp(dir=APP)
        self.path = os.path.join(folder, "Notes.md")
        patch = mock.patch.object(vector_work, "notes_folder", lambda: folder)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(setattr, vector_learn, "paused_until", vector_learn.paused_until)
        vector_learn.paused_until = 0

    def test_saved_word_for_word(self):
        self.assertEqual(vector_cube.take_down("compare the two cohorts"), "Noted.")
        with open(self.path, encoding="utf-8") as source:
            self.assertIn("compare the two cohorts", source.read())

    def test_nothing_private(self):
        self.assertIn("kept nothing", vector_cube.take_down("my patient has cancer"))
        vector_learn.something_private()
        self.assertIn("kept nothing", vector_cube.take_down("buy milk"))  # the ten minutes after it
        self.assertEqual(vector_cube.take_down("Never mind."), "Nothing noted.")
        self.assertFalse(os.path.exists(self.path))

    def test_the_connector_hands_it_over(self):
        self.assertEqual(list(bridge.obey(lambda words: f"Got {words}", "buy milk")), ["Got buy milk"])

    def test_not_for_ever(self):
        modes = vector_modes.Modes()
        modes.expect(vector_cube.take_down, -1)
        self.assertIsNone(modes.expected())


if __name__ == "__main__":
    unittest.main()
