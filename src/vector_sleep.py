"""Vector's nights: on his charger and asleep, for vector_claude_bridge.py.

He goes with his own built-in "go home" and "go to sleep", so nothing here drives him,
and outside his sleeping hours nothing here is connected to him at all. If someone talks
to him, touches him or picks him up at night, he is left alone until it has been quiet
for a few minutes, then goes back to sleep.

If he can't find his charger, or it stops giving him power, he asks for help once and
sleeps where he is. He can only tell that he is on it while it has power, so if the contact
goes and he hasn't moved, he must not be sent off to look for it.

The hours come from the setup script. What people tell him ("stay up tonight") is kept in
sleep.json next to this file. Delete that file to go back to the usual hours.
"""
import datetime
import json
import math
import os
import re
import threading
import time

import vector_body

SAVED_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sleep.json")
HOURS_RE = re.compile(r"([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)")
TIME_RE = re.compile(r"([01]?\d|2[0-3]):([0-5]\d)")
ASLEEP = 0x400  # the status bit he sets while he sleeps
EARLY_SECONDS = 300  # he sets off for the charger this long before he should be asleep
QUIET_SECONDS = 300  # how long to leave him alone after someone wanted him
HOME_SECONDS = 240  # finding the charger takes him a while, so don't ask again before this
SLEEP_SECONDS = 90
SETTLE_SECONDS = 15  # the contact comes and goes while he backs onto the charger
MAX_TRIES = 3  # to find the charger. After that he asks for help and sleeps where he is
MOVED_MM = 10  # further than this from where he had contact, he has left the charger
ASK_HOURS = 2  # after bedtime he only speaks up if someone was with him just now
CHECK_SECONDS = 20
NAP_HOURS, MOST_HOURS = 2, 14  # when told to sleep at once: a nap if the morning is further off than that
DAY = datetime.timedelta(days=1)
NOT_FOUND = "I can't find my charger. See that it's plugged in, then put me on it, please."
NO_POWER = "My charger isn't giving me any power. See that it's plugged in, please."


class SleepError(Exception):
    """Something Claude should be told about in plain words."""


def at_time(day, text):
    """The moment on that day, on this computer's clock."""
    found = TIME_RE.fullmatch(str(text).strip())
    if not found:
        raise SleepError("times must look like 22:00")
    return datetime.datetime(day.year, day.month, day.day, int(found[1]), int(found[2]))


class Night:
    """Knows when he should sleep, and sees to it."""

    def __init__(self, hours, pod, robot, busy, log):
        if not HOURS_RE.fullmatch(hours):
            raise SleepError("BRIDGE_SLEEP must be off, or look like 22:00-07:00")
        self.pod, self.robot, self.busy, self.log = pod, robot, busy, log
        self.lock = threading.Lock()
        self.hours = hours
        # What was said about one night: (start, end, when it stops counting). No start: he stays up.
        self.once = None
        self.wanted_at = self.asked_at = self.asleep_at = float("-inf")
        self.on_charger_at = self.off_charger_at = float("-inf")
        self.tries, self.asked_for_help = 0, False
        self.at_once = False
        self.say = None  # say(text, at_night=False, kind="routine"), once there is a voice for it
        self.seat = None  # where he last had contact with his charger, until he moves or is lifted
        try:
            with open(SAVED_FILE, encoding="utf-8") as source:
                saved = json.load(source)
            if saved["hours"] is None or HOURS_RE.fullmatch(saved["hours"]):
                self.hours = saved["hours"]
            if saved["once"]:
                self.once = tuple(at and datetime.datetime.fromisoformat(at) for at in saved["once"])
            night = self.tonight(datetime.datetime.now())
            if night and saved.get("until") == night[1].isoformat():  # started again during the night
                self.tries, self.asked_for_help = int(saved["tries"]), bool(saved["asked_for_help"])
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError):
            log("sleep: sleep.json is damaged, so the usual hours count")

    # When

    def usual(self, now):
        """The night he is in, or the next one: (start, end), or None if he has no hours."""
        if not self.hours:
            return None
        start, end = self.hours.split("-")
        night = at_time(now - DAY, start), at_time(now - DAY, end)
        if night[1] <= night[0]:
            night = night[0], night[1] + DAY
        while night[1] <= now:
            night = night[0] + DAY, night[1] + DAY
        return night

    def tonight(self, now):
        """Like usual(), with what people said about this one night. No start: he stays up."""
        if self.once and now < self.once[2]:
            return self.once[:2]
        return self.usual(now)

    def _ahead(self, now):
        """tonight(), but if he was told to get up early and has, the usual end counts again. He may go back to bed."""
        night = self.tonight(now)
        return night if night and night[1] > now else self.usual(now)

    def change(self, night, asleep_from=None, awake_from=None):
        """What the bedtime tool does. Returns text for Claude."""
        now = datetime.datetime.now().replace(second=0, microsecond=0)
        with self.lock:
            napping = self._sleeping_by_day(now)
            if night == "every":
                if asleep_from == "never":
                    self.hours = None
                else:
                    start, end = (self.hours or "22:00-07:00").split("-")
                    start = f"{at_time(now, asleep_from):%H:%M}" if asleep_from else start
                    end = f"{at_time(now, awake_from):%H:%M}" if awake_from else end
                    if start == end:
                        raise SleepError("the two times are the same")
                    self.hours = f"{start}-{end}"
                self.once = None
            elif asleep_from == "usual" or asleep_from == "never" and napping:
                self.once = None  # told to wake up from a nap, he still goes to bed tonight
            else:
                self.once = self._one_night(now, asleep_from, awake_from)
                self.at_once = asleep_from == "now"
            self.tries, self.asked_for_help, self.asked_at = 0, False, float("-inf")
            self._save()
        self.log("sleep: hours changed")
        if napping and night == "this" and not self.once:  # or he says that he won't sleep tonight either
            return "Done. The nap is over, and nothing else has changed. " + self.describe()
        return "Done. " + self.describe()

    def _sleeping_by_day(self, now):
        night, usual = self.tonight(now), self.usual(now)
        return bool(self.once and night and night[0] and night[0] <= now and not (usual and usual[0] <= now))

    def hibernate(self):
        """Go to the charger and sleep: until the morning if that is near enough, otherwise for a nap. Returns what he says."""
        now = datetime.datetime.now()
        night = self._ahead(now)
        if night and night[1] - now <= MOST_HOURS * datetime.timedelta(hours=1):
            until = night[1]
        else:
            until = now + NAP_HOURS * datetime.timedelta(hours=1)
        self.change("this", "now", f"{until:%H:%M}")
        return f"Hibernating until {until:%H:%M}. Try not to ruin anything."

    def _save(self):
        night = self.tonight(datetime.datetime.now())
        with open(SAVED_FILE + ".new", "w", encoding="utf-8") as out:
            json.dump({"hours": self.hours, "once": self.once and [at and at.isoformat() for at in self.once],
                       "until": night and night[1].isoformat(), "tries": self.tries,
                       "asked_for_help": self.asked_for_help}, out)
        os.replace(SAVED_FILE + ".new", SAVED_FILE)

    def _one_night(self, now, asleep_from, awake_from):
        usual = self.usual(now) or (at_time(now, "22:00"), at_time(now, "22:00") + 9 * datetime.timedelta(hours=1))
        start, end = self._ahead(now) or usual
        if asleep_from == "now":
            start = now
        elif asleep_from == "never":
            start = None
        elif asleep_from:
            start = at_time(now, asleep_from)
            if start < now and not usual[0] <= start:  # earlier today, so tomorrow is meant
                start += DAY
            elif usual[0] <= start - DAY:  # last night, after midnight
                start -= DAY
        elif start is None:
            start = usual[0]
        if awake_from:
            end = at_time(start or now, awake_from)
            end += DAY if end <= (start or now) else datetime.timedelta()
        elif asleep_from == "now" and end - now > MOST_HOURS * datetime.timedelta(hours=1):
            end = now + NAP_HOURS * datetime.timedelta(hours=1)
        if start and start >= end:  # they want him up for the whole night
            start = None
        # A nap leaves the night after it alone. Getting up early doesn't mean going back to bed.
        return start, end, max(end, usual[1]) if end > usual[0] else end

    def describe(self):
        now = datetime.datetime.now()
        night = self.tonight(now)
        usual = "You have no regular sleeping hours." if not self.hours else (
            "Every night you sleep on your charger from {} to {}.".format(*self.hours.split("-")))
        if not self.once or now >= self.once[2]:
            return usual
        if night[0] is None:
            return usual + f" This one night you stay up, until {night[1]:%A %H:%M}."
        return usual + f" This one night it is from {night[0]:%A %H:%M} to {night[1]:%A %H:%M}."

    def prompt(self):
        now = datetime.datetime.now()
        night = self.tonight(now)
        text = "\n\n" + self.describe() + (
            " Outside those hours you do as you please. If the person tells you to stay up, sleep in, go to bed or "
            "change your hours, use bedtime, and never promise it without using that.")
        if self._time_to_sleep():
            text += (" It is your sleeping time now. Answer briefly. You go back to sleep a few minutes after this, "
                     "unless they tell you to stay up.")
        return text

    # Making it happen

    def wanted(self, answered=False):
        """Someone wants him, or was just answered, so leave him alone for a while."""
        self.at_once = self.at_once and answered  # go to bed now means as soon as he has answered
        self.wanted_at = time.monotonic()

    def _sit(self, state):
        """Remember where he had contact with his charger, for as long as he stays there."""
        if state.on_charger:
            self.seat = state.origin, state.x, state.y
        elif self.seat and (state.off_ground or state.origin != self.seat[0]
                            or math.dist((state.x, state.y), self.seat[1:]) > MOVED_MM):
            self.seat = None

    def next_step(self, now, on_charger, asleep):
        """What to ask of him: "home", "sleep", "help" or nothing. `now` is time.monotonic()."""
        if asleep:
            self.asleep_at, self.at_once = now, False
        if on_charger:
            self.on_charger_at = now
        else:
            self.off_charger_at = now
        quiet = 10 if self.at_once else QUIET_SECONDS
        if self.busy() or now - self.wanted_at < quiet:
            return None
        settled = now - self.asleep_at < 60  # he stirs now and then
        early = not self._time_to_sleep()
        if on_charger or self.seat:
            if on_charger:
                self.tries = 0
            if now - (self.off_charger_at if on_charger else self.on_charger_at) < SETTLE_SECONDS:
                return None
            if not on_charger and self._may_ask(now):
                return "help"
            if not settled and not early and now - self.asked_at >= SLEEP_SECONDS:
                return "sleep"
        elif now - self.asked_at >= HOME_SECONDS:
            if self.tries < MAX_TRIES:
                return "home"
            if self._may_ask(now):
                return "help"
            if not settled and not early:
                return "sleep"
        return None

    def _may_ask(self, now):
        """True once a night, and only while someone is likely to be up."""
        if self.asked_for_help or not self.say:
            return False
        night = self.tonight(datetime.datetime.now())
        lately = datetime.datetime.now() - night[0] < ASK_HOURS * datetime.timedelta(hours=1)
        return lately or now - self.wanted_at < 2 * QUIET_SECONDS + MAX_TRIES * HOME_SECONDS

    def _time_to_sleep(self):
        now = datetime.datetime.now()
        night = self.tonight(now)
        return bool(night and night[0] and night[0] <= now < night[1])

    def quiet(self):
        """True in the usual hours too, even if he was told to stay up."""
        now = datetime.datetime.now()
        night = self.usual(now)
        return bool(night and night[0] <= now) or self._time_to_sleep()

    def _due(self):
        """True from a little before he should be asleep until he may get up."""
        now = datetime.datetime.now()
        night = self.tonight(now)
        return bool(night and night[0] and night[0] - datetime.timedelta(seconds=EARLY_SECONDS) <= now < night[1])

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        slept = trouble = False
        while True:
            try:
                if self._due():
                    self._watch_over()
                    slept, trouble = True, False
                elif slept:
                    slept = False
                    asked, self.tries, self.asked_for_help = self.asked_for_help, 0, False
                    if time.monotonic() - self.asleep_at < 60 + CHECK_SECONDS:
                        self._wake()
                    # The power went while everyone was asleep.
                    if self.say and self.seat and not asked and self.on_charger_at < self.off_charger_at:
                        self.say(NO_POWER, kind="asked")
            except Exception as err:  # he may be off, or WirePod may be starting
                if not trouble:
                    self.log(f"sleep: can't reach him, trying again: {type(err).__name__}: {err}")
                trouble = True
            time.sleep(CHECK_SECONDS)

    def _watch_over(self):
        """Follow him for up to ten minutes, and send him to his charger or to sleep when needed."""
        channel, auth = vector_body.open_channel(self.pod, self.robot)
        try:
            events = channel.unary_stream(vector_body.SERVICE + "EventStream", lambda b: b, lambda b: b)
            intent = channel.unary_unary(vector_body.SERVICE + "AppIntent", lambda b: b, lambda b: b)
            wanted = vector_body.pack((1, vector_body.pack((1, b"robot_state"), (1, b"wake_word"))),
                                      (3, b"vector-claude-sleep"))
            looked, usual, touches = float("-inf"), None, 0
            for raw in vector_body.lively(events(wanted, metadata=auth, timeout=600)):
                event, now = vector_body.unpack(vector_body.unpack(raw).get(2, b"")), time.monotonic()
                if 1 in vector_body.unpack(event.get(3, b"")):  # "Hey Vector"
                    self.wanted()
                if 10 not in event:
                    continue
                fields, state = vector_body.unpack(event[10]), vector_body.State(event[10])
                self._sit(state)
                touch = vector_body.unpack(fields.get(17, b"")).get(1, 0)
                usual = touch if usual is None else usual
                touches = touches + 1 if touch > usual + 50 else 0
                if touches > 5 or state.off_ground:
                    self.wanted()
                asleep = bool(fields.get(15, 0) & ASLEEP)
                if now - looked < 2:
                    continue
                looked = now
                if not self._due():
                    return
                step = self.next_step(now, state.on_charger, asleep)
                if step == "help":
                    self.asked_at, self.asked_for_help = now, True
                    self._save()
                    self.log("sleep: asking for help, because his charger "
                             + ("has no power" if self.seat else "can't be found"))
                    self.say(NO_POWER if self.seat else NOT_FOUND, at_night=True, kind="asked")
                elif step:
                    self.asked_at = now
                    self.tries += step == "home"
                    self._save()
                    self.log("sleep: " + ("going to his charger" if step == "home" else "going to sleep"
                                          + ("" if state.on_charger else ", without power from his charger")))
                    name = b"intent_system_charger" if step == "home" else b"intent_system_sleep"
                    intent(vector_body.pack((1, name)), metadata=auth, timeout=10)
        except vector_body.grpc.RpcError as err:
            if err.code() != vector_body.grpc.StatusCode.DEADLINE_EXCEEDED:
                raise
        finally:
            channel.close()

    def _wake(self):
        """Taking hold of him for a moment wakes him. After that he does as he pleases."""
        channel, auth = vector_body.open_channel(self.pod, self.robot)
        try:
            held = threading.Event()

            def requests():
                yield vector_body.pack((2, vector_body.pack((1, vector_body.DEFAULT_CONTROL))))
                held.wait(5)
                yield vector_body.pack((1, b""))

            stream = channel.stream_stream(vector_body.SERVICE + "BehaviorControl", lambda b: b, lambda b: b)
            for raw in stream(requests(), metadata=auth, timeout=8):
                if 1 in vector_body.unpack(raw):
                    held.set()
                    time.sleep(0.5)
                    break
        finally:
            channel.close()
        self.log("sleep: good morning")


TOOL = {
    "name": "bedtime",
    "description": "Change when you sleep. Use it when the person tells you to stay up, go to bed, sleep in, get up or "
                   "keep other hours. Leave out a time that stays as it is.",
    "inputSchema": {
        "type": "object", "required": ["night"], "additionalProperties": False, "properties": {
            "night": {"type": "string", "enum": ["this", "every"],
                      "description": "this for the current or the next night only, every for all nights."},
            "asleep_from": {"type": "string", "description": "A 24 hour time such as 23:30, now, never (stay up all "
                                                             "night), or usual (wake up from a nap, or undo what was "
                                                             "said about this night)."},
            "awake_from": {"type": "string", "description": "A 24 hour time such as 07:00, only if they said one. Told to sleep "
                                                             "now by day, you take a nap of two hours without it."}}}}
