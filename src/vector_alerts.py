"""Reminders for the calendar, and a red bar on the screen while something runs, for vector_claude_bridge.py.

Five minutes before an event he looks up with crimson eyes and says what is about to start. He says
it again every minute until someone touches or lifts him, tells him to stand down, or it starts.
He is only held for the few seconds this takes. In his sleeping hours he says nothing.

What an event is called goes straight from the calendar to his voice. Claude doesn't see it.

The bar (vector_bar.py) is there while a job, or a command started with vector-run, is at work.
"""
import datetime
import math
import os
import subprocess
import sys
import threading
import time

import vector_body
import vector_extras
import vector_research
import vector_work

EARLY = datetime.timedelta(minutes=5)
FETCH_SECONDS = 300
CHECK_SECONDS = 5
AGAIN_SECONDS = 60
BAR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vector_bar.py")


class Reminders:
    def __init__(self):
        self.vector = None
        self.coming = []  # (when, what) from the calendar
        self.told = set()  # the same, once he has begun on it
        self.stood_down = float("-inf")

    def start(self, vector):
        self.vector = vector
        if vector.events:
            threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        fetch_at, trouble = 0.0, False
        while True:
            if time.monotonic() >= fetch_at:
                fetch_at = time.monotonic() + FETCH_SECONDS
                try:
                    self.coming, trouble = [(at, what) for at, what, all_day in self.vector.events() if not all_day], False
                except Exception as err:  # then what was known before counts
                    if not trouble:
                        self.vector.log(f"alerts: no calendar: {type(err).__name__}")
                    trouble = True
            for event in self.due(datetime.datetime.now().astimezone()):
                threading.Thread(target=self.remind, args=event, daemon=True).start()
            time.sleep(CHECK_SECONDS)

    def due(self, now):
        """What he has to begin on now. In his sleeping hours nothing, but it may still be time for it when they end."""
        if self.vector.night():
            return []
        self.told = {event for event in self.told if event[0] > now - datetime.timedelta(days=1)}
        due = [event for event in self.coming if event not in self.told and event[0] - EARLY <= now < event[0]]
        self.told.update(due)
        return due

    def remind(self, at, what):
        began = time.monotonic()
        what = vector_extras.presentable(what)

        def left():
            return (at - datetime.datetime.now().astimezone()).total_seconds()

        def words():
            minutes = max(1, math.ceil(left() / 60))
            return f"{what} starts in {minutes} minute{'s' * (minutes != 1)}."
        while left() > 0 and self.stood_down < began and not self.vector.night():
            tried = time.monotonic()
            said = self.vector.tell(words, "alert", kind="event", within=min(AGAIN_SECONDS - 5, left()))
            if said == "dismissed":
                break
            wait = min(AGAIN_SECONDS - (time.monotonic() - tried), left())
            if wait > 0 and self.stood_down < began and self.vector.touched(wait):
                self.vector.say("Noted.", within=5, kind="asked")
                break
        self.vector.log("alerts: a reminder is over")


class Bar:
    """Shows the bar while something runs. It goes when this program ends, because it waits for that."""

    def __init__(self):
        self.process = self.log = None
        self.failed = False  # not again before the next time something runs

    def start(self, log):
        self.log = log
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while True:
            try:
                self.follow(vector_work.running() or vector_research.at_work())
            except OSError as err:
                self.log(f"alerts: no bar: {type(err).__name__}")
                self.failed = True
            time.sleep(2)

    def follow(self, busy):
        if not busy:
            self.failed = False
            if self.process:
                self.process.stdin.close()
                self.process = None
        elif self.process and self.process.poll() is not None:
            self.process, self.failed = None, True
        elif not self.process and not self.failed:
            self.process = subprocess.Popen([sys.executable, BAR], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                            stderr=subprocess.DEVNULL)


REMINDERS = Reminders()
TOOLS = []


def run(name, arguments):
    raise ValueError("there is no such tool")


def prompt():
    return ""


def start(vector):
    REMINDERS.start(vector)
    if vector.bar:
        Bar().start(vector.log)


def stand_down():
    REMINDERS.stood_down = time.monotonic()
