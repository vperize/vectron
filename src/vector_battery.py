"""A record of Vector's battery and charger, for vector_claude_bridge.py.

It shows afterwards why he went quiet: an empty battery, his button, or only the Wi-Fi. He is
listened to and asked for his battery once a minute, and never held, moved or woken.

Each line in battery.log, next to this file, has a time and what was seen then: when he left his
charger and whether he was lifted off it, when he came back to it, his battery now and then, and
when he could no longer be reached, with the last that was known of him. Lines go after two weeks.
"""
import contextlib
import datetime
import os
import threading
import time

import vector_body
from vector_sleep import ASLEEP

RECORD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "battery.log")
KEEP_DAYS = 14
BUTTON = 0x10  # the status bit while his button is pressed. Five seconds of that switch him off
LEVELS = {1: "low", 2: "normal", 3: "full"}
ASK_SECONDS = 60  # between two looks at his battery
SETTLE_SECONDS = 10  # the contact comes and goes while he backs onto the charger
JUST_SECONDS = 10  # how long before he was gone his button still explains it
LIFT_SECONDS = 3  # lifted off his charger, he notices that he is in the air a little after the contact goes
AGAIN_SECONDS = 20  # before trying again to reach him
STOOD_STILL_SECONDS = 120  # nothing here takes that long, so this PC was asleep


def lasted(seconds):
    minutes = int(seconds // 60)
    if not minutes:
        return f"{int(seconds)} s"
    return f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min"


def clock(then, now):
    then, now = (datetime.datetime.fromtimestamp(at) for at in (then, now))
    return f"{then:%H:%M:%S}" if then.date() == now.date() else f"{then:%Y-%m-%d %H:%M:%S}"


class Record:
    def __init__(self, vector):
        self.vector = vector
        self.state = None  # his latest sensor update
        self.asleep = False
        self.seen_at = self.running_at = None  # when that was, and when this was last at work
        self.button_at = self.asked_at = self.wrote_at = float("-inf")
        self.level, self.volts, self.on_platform = None, 0.0, False
        self.on_charger = None  # once it has settled. None: not known, because he was out of reach
        self.changed_at = None  # since when his contact with the charger is different from that
        self.lifted = False  # whether he was in the air just then
        self.left_at = None  # since when he has been off it, if that was seen
        self.gone_since = None  # when he was last seen, once it is written that he can't be reached
        self.missing = False
        self.tidied = None  # the day on which old lines were last taken out
        self.trouble = False

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        self.write("The connector started.", time.time())
        while True:
            heard, reason = False, "he sends no sensor updates"
            try:
                channel, auth = self.vector.connect()
                try:
                    ask = channel.unary_unary(vector_body.SERVICE + "BatteryState", lambda b: b, lambda b: b)
                    for raw in self._updates(channel, auth):
                        event = vector_body.unpack(vector_body.unpack(raw).get(2, b""))
                        if 10 in event:
                            heard = True
                            self.noticed(event[10], time.time(), lambda: ask(b"", metadata=auth, timeout=5))
                finally:
                    channel.close()
            except vector_body.BodyError as err:
                reason = str(err)
            except vector_body.grpc.RpcError as err:
                reason = err.code().name
            except Exception as err:
                reason = type(err).__name__
                if heard and not self.trouble:  # a fault in here, not his doing
                    self.trouble = True
                    self.vector.log(f"battery: {reason}")
            if not heard:  # otherwise one try to get him back comes first, because short gaps are common
                self.lost(reason, time.time())
            time.sleep(1 if heard else AGAIN_SECONDS)

    def _updates(self, channel, auth):
        events = channel.unary_stream(vector_body.SERVICE + "EventStream", lambda b: b, lambda b: b)
        wanted = vector_body.pack((1, vector_body.pack((1, b"robot_state"))), (3, b"vector-claude-battery"))
        return vector_body.lively(events(wanted, metadata=auth, timeout=600))

    # What is seen

    def noticed(self, raw, now, ask):
        """One sensor update. ask() returns his BatteryState message."""
        self._still_running(now)
        status = vector_body.unpack(raw).get(15, 0)
        self.state, self.seen_at, self.asleep = vector_body.State(raw), now, bool(status & ASLEEP)
        if status & BUTTON:
            self.button_at = now
        if self.state.on_charger == self.on_charger:
            self.changed_at = None
        elif self.changed_at is None:
            self.changed_at, self.lifted = now, self.state.off_ground
        elif now - self.changed_at <= LIFT_SECONDS:
            self.lifted |= self.state.off_ground
        settled = self.changed_at is not None and now - self.changed_at >= SETTLE_SECONDS
        before = self.level
        if self.on_charger is None or settled or now - self.asked_at >= ASK_SECONDS:
            self._ask(now, ask)
        if self.on_charger is None:  # the first of him, or the first after he was gone
            away = f" after {lasted(now - self.gone_since)}" if self.gone_since else ""
            self.on_charger, self.missing = self.state.on_charger, False
            self.changed_at = self.left_at = self.gone_since = None
            self.write(f"Reached{away}: {self.describe(now)}.", now)
        elif settled:
            self._contact(now)
        elif self.level != before or now - self.wrote_at >= self._pause():
            self.write(f"{self.describe(now)}.", now)

    def _ask(self, now, ask):
        self.asked_at = now
        try:
            battery = vector_body.unpack(ask())
        except vector_body.grpc.RpcError:  # what was known before still stands
            return
        self.level, self.volts = LEVELS.get(battery.get(2)), battery.get(3, 0.0)
        self.on_platform = bool(battery.get(5))

    def _pause(self):
        """How long until the next line if nothing happens. His last minutes matter most."""
        if self.on_charger:
            return 1800
        return ASK_SECONDS if self.level == "low" else 300

    def _contact(self, now):
        self.on_charger, since, self.changed_at = self.state.on_charger, self.changed_at, None
        if self.on_charger:
            what, self.left_at = "Back on his charger", None
        else:
            self.left_at = since
            if self.lifted:
                what = "Lifted off his charger"
            elif self.on_platform:
                what = "Got no more power from his charger, though he still stood on it,"
            else:
                what = "Drove off his charger"
        self.write(f"{what} at {clock(since, now)}. Now {self.describe(now)}.", now)

    def lost(self, reason, now):
        """He can't be reached. Written once, until he is back."""
        self._still_running(now)
        if self.missing:
            return
        self.missing = True
        text = f"Can't be reached: {reason}."
        if self.seen_at:
            text += f" Last seen at {clock(self.seen_at, now)}, {self.describe(self.seen_at)}."
            if self.seen_at - self.button_at <= JUST_SECONDS:
                text += " His button was pressed just before."
        self.gone_since, self.on_charger, self.level = self.seen_at, None, None  # it may all be different once he is back
        self.write(text, now)

    def _still_running(self, now):
        """Nothing was seen while this PC was asleep, so that must not look like something he did."""
        before, self.running_at = self.running_at, now
        if before and now - before > STOOD_STILL_SECONDS:
            self.write(f"This PC was asleep for {lasted(now - before)}, so nothing was seen in that time.", now)
            self.on_charger = None

    def describe(self, now):
        where = "on his charger" if self.state.on_charger else "off his charger"
        since = self.left_at or self.changed_at
        if since and not self.state.on_charger:
            where += f" for {lasted(now - since)}"
        return ", ".join([where] + ["charging"] * self.state.charging + ["held or lifted"] * self.state.off_ground
                         + ["asleep"] * self.asleep
                         + [f"battery {self.level}, {self.volts:.2f} volts" if self.level else "battery unknown"])

    # The file

    def write(self, text, now):
        self.wrote_at = now
        at = datetime.datetime.fromtimestamp(now)
        if self.tidied != at.date():
            self.tidied = at.date()
            with contextlib.suppress(OSError):  # not there yet, or open in another program
                self._tidy(at)
        try:
            with open(RECORD, "a", encoding="utf-8") as out:
                out.write(f"{at:%Y-%m-%d %H:%M:%S}  {text[0].upper()}{text[1:]}\n")
            self.trouble = False
        except OSError as err:
            if not self.trouble:
                self.vector.log(f"battery: can't write to battery.log: {type(err).__name__}")
            self.trouble = True

    def _tidy(self, now):
        oldest = f"{now - datetime.timedelta(days=KEEP_DAYS):%Y-%m-%d}"
        with open(RECORD, encoding="utf-8") as source:
            lines = source.readlines()
        kept = [line for line in lines if line >= oldest]
        if len(kept) < len(lines):
            with open(RECORD + ".new", "w", encoding="utf-8") as out:
                out.writelines(kept)
            os.replace(RECORD + ".new", RECORD)


TOOLS = []


def run(name, arguments):
    raise ValueError("there is no such tool")


def prompt():
    return ""


def start(vector):
    Record(vector).start()
