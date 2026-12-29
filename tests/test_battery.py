"""The record of his battery and charger. No robot, no WirePod and no Claude."""
import datetime
import os
import types
import unittest
from unittest import mock

from setup_app import APP  # first, because it decides which copy the rest comes from

import vector_battery
import vector_body

NOON = datetime.datetime(2026, 1, 5, 12).timestamp()
ON, CHARGING, LIFTED, ASLEEP = vector_body.ON_CHARGER, vector_body.CHARGING, vector_body.PICKED_UP, vector_battery.ASLEEP


class Lost(vector_body.grpc.RpcError):
    def code(self):
        return vector_body.grpc.StatusCode.UNAVAILABLE


class Battery(unittest.TestCase):
    def setUp(self):
        self.now, self.battery, self.logged = NOON, (2, 3.9, True), []
        self.addCleanup(lambda: os.path.exists(vector_battery.RECORD) and os.remove(vector_battery.RECORD))
        self.vector = types.SimpleNamespace(log=self.logged.append)
        self.record = vector_battery.Record(self.vector)

    def ask(self):
        if not self.battery:
            raise Lost
        level, volts, platform = self.battery
        return vector_body.pack((2, level), (3, volts), (5, platform))

    def see(self, status, seconds=1):
        """He sends the same for so many seconds."""
        for _ in range(seconds):
            self.now += 1
            self.record.noticed(vector_body.pack((15, status)), self.now, self.ask)

    def lines(self):
        """What was written since the last look, without the date."""
        with open(vector_battery.RECORD, encoding="utf-8") as source:
            lines = [line.rstrip("\n").split(" ", 1)[1] for line in source]
        new, self.read = lines[getattr(self, "read", 0):], len(lines)
        return new

    def test_flat_battery_after_being_lifted_off(self):
        """What happened to a real one, and nothing showed why he was gone."""
        self.see(ON | CHARGING, 60)
        self.see(LIFTED, 20)
        self.assertEqual(self.lines(), [
            "12:00:01  Reached: on his charger, charging, battery normal, 3.90 volts.",
            "12:01:11  Lifted off his charger at 12:01:01. Now off his charger for 10 s, held or lifted, battery normal, 3.90 volts."])
        self.battery = 1, 3.55, False
        self.see(ASLEEP, 6000)
        lines = self.lines()
        self.assertIn("off his charger for 1 min, asleep, battery low, 3.55 volts", lines[0].lower())
        self.assertGreater(len(lines), 90)  # each minute, now that it is low
        self.record.lost("Vector did not answer over Wi-Fi", self.now + 20)
        self.assertEqual(self.lines(), [
            "13:41:40  Can't be reached: Vector did not answer over Wi-Fi. Last seen at 13:41:20, "
            "off his charger for 1 h 40 min, asleep, battery low, 3.55 volts."])

    def test_back_again(self):
        self.see(0, 5)
        for wait in range(20, 7200, 20):
            self.record.lost("Vector did not answer over Wi-Fi", self.now + wait)
        self.assertEqual(len(self.lines()), 2)  # once
        self.now, self.battery = self.now + 7200, (1, 3.7, True)
        self.see(ON | CHARGING, 30)
        self.assertEqual(self.lines(), ["14:00:06  Reached after 2 h 0 min: on his charger, charging, battery low, 3.70 volts."])

    def test_his_button(self):
        self.see(0, 100)
        self.see(vector_battery.BUTTON, 5)
        self.record.lost("gone", self.now + 20)
        self.assertTrue(self.lines()[-1].endswith("His button was pressed just before."))

    def test_an_earlier_press_does_not_count(self):
        self.see(vector_battery.BUTTON)
        self.see(0, 100)
        self.record.lost("gone", self.now + 20)
        self.assertNotIn("button", self.lines()[-1])

    def test_gone_right_after_leaving_the_charger(self):
        self.see(ON)
        self.see(LIFTED, 4)
        self.record.lost("gone", self.now + 20)
        self.assertIn("off his charger for 3 s, held or lifted", self.lines()[-1])

    def test_drives_off_and_comes_back(self):
        self.see(ON, 5)
        self.battery = 2, 3.9, False
        self.see(0, 8)
        self.see(LIFTED, 60)  # later than that, so it isn't how he left
        self.see(0, 60)
        for _ in range(3):  # backing onto it
            self.see(ON, 2)
            self.see(0, 2)
        self.see(ON, 20)
        _, left, back = [line.split("  ")[1].split(". Now")[0] for line in self.lines()]
        self.assertEqual((left, back), ("Drove off his charger at 12:00:06", "Back on his charger at 12:02:26"))

    def test_charger_without_power(self):
        self.see(ON, 5)
        self.see(0, 20)
        self.assertIn("Got no more power from his charger", self.lines()[-1])

    def test_lines_now_and_then(self):
        self.see(ON, 3 * 3600 - 60)
        self.assertEqual(len(self.lines()), 6)
        self.see(0, 3600)
        self.assertEqual(len(self.lines()), 12)

    def test_the_pc_was_asleep(self):
        """He may have done anything in that time, and he wasn't gone."""
        self.see(ON, 5)
        self.lines()
        self.now += 8 * 3600
        self.see(0, 30)
        self.assertEqual(self.lines(), [
            "20:00:06  This PC was asleep for 8 h 0 min, so nothing was seen in that time.",
            "20:00:06  Reached: off his charger, battery normal, 3.90 volts."])

    def test_no_word_about_his_battery(self):
        self.battery = None
        self.see(0, 5)
        self.assertEqual(self.lines(), ["12:00:01  Reached: off his charger, battery unknown."])

    def test_old_lines_go(self):
        with open(vector_battery.RECORD, "w", encoding="utf-8") as out:
            out.write("2025-12-21 23:59:59  Old.\n2025-12-22 00:00:00  Not so old.\n")
        self.see(0)
        with open(vector_battery.RECORD, encoding="utf-8") as source:
            lines = source.readlines()
        self.assertEqual([lines[0], len(lines)], ["2025-12-22 00:00:00  Not so old.\n", 2])
        self.assertFalse(os.path.exists(vector_battery.RECORD + ".new"))

    def test_a_file_that_can_not_be_written(self):
        with mock.patch.object(vector_battery, "RECORD", APP):
            self.see(0, 1000)
        self.assertEqual(len(self.logged), 1)

    def run_for(self, *connections):
        """The real loop, with one entry for each try to connect: an error, or the updates he sends."""
        waits, tries = [], iter(connections)

        def connect():
            this = next(tries, None)
            if this is None:
                raise SystemExit
            if isinstance(this, Exception):
                raise this
            asked = mock.Mock(return_value=vector_body.pack((2, 2), (3, 3.9)))
            channel = mock.Mock()
            channel.unary_unary.return_value = asked
            channel.unary_stream.return_value = lambda *args, **more: iter(this)
            self.channels.append((channel, asked))
            return channel, ()
        self.channels, self.vector.connect = [], connect
        with mock.patch.object(vector_battery.time, "sleep", waits.append), self.assertRaises(SystemExit):
            self.record._run()
        return waits

    def test_only_listens(self):
        update = vector_body.pack((2, vector_body.pack((10, vector_body.pack((15, ON))))))
        self.run_for([update] * 3)
        channel, asked = self.channels[0]
        self.assertEqual([call.args[0].rsplit("/", 1)[1] for call in channel.unary_unary.call_args_list], ["BatteryState"])
        self.assertEqual([call.args[0].rsplit("/", 1)[1] for call in channel.unary_stream.call_args_list], ["EventStream"])
        channel.stream_stream.assert_not_called()  # this is how one takes hold of him
        self.assertEqual(asked.call_count, 1)
        channel.close.assert_called_once()

    def test_a_short_gap_is_not_written(self):
        update = vector_body.pack((2, vector_body.pack((10, vector_body.pack((15, ON))))))
        gone = vector_body.BodyError("Vector did not answer over Wi-Fi")
        waits = self.run_for([update], [update], gone, gone, [update])
        self.assertEqual([line.split("  ")[1].split(":")[0] for line in self.lines()],
                         ["The connector started.", "Reached", "Can't be reached", "Reached after 0 s"])
        self.assertEqual(waits, [1, 1, vector_battery.AGAIN_SECONDS, vector_battery.AGAIN_SECONDS, 1])

    def test_nothing_for_claude(self):
        """So he gets no tool or words more than before."""
        self.assertEqual((vector_battery.TOOLS, vector_battery.prompt()), ([], ""))


if __name__ == "__main__":
    unittest.main()
