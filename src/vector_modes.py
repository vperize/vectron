"""What Vector may speak up for right now, for vector_claude_bridge.py.

His cube sets the mode, see vector_cube.py. In deep focus, and during a focus session, he only
passes on what can't wait. The rest is not lost: he says it afterwards.

Nothing here talks to him or waits for anything, so any thread may use it at any time.
"""
import threading
import time

DEEP, STANDARD, CAPTURE = "deep focus", "standard", "rapid capture"
# Kinds of news that never wait: an event about to start, an analysis they started themselves and
# are waiting for, and an answer to something they just did.
ALWAYS = {"event", "analysis", "asked"}


class Modes:
    def __init__(self):
        self.lock = threading.Lock()
        self.mode, self.since = STANDARD, time.monotonic()
        self.session = False  # a focus session is running
        self._next = None  # (who takes what they say next, until when)

    def set(self, mode):
        """Returns whether that is a change."""
        with self.lock:
            if mode == self.mode:
                return False
            self.mode, self.since = mode, time.monotonic()
            return True

    def allows(self, kind):
        return kind in ALWAYS or not (self.session or self.mode == DEEP)

    def expect(self, take, seconds):
        """The next thing they say goes to take(words), and not to Claude. It returns what he answers. None: no longer."""
        with self.lock:
            self._next = (take, time.monotonic() + seconds) if take else None

    def expected(self):
        """Who takes what they just said, or None. This counts once."""
        with self.lock:
            waiting, self._next = self._next, None
        return waiting[0] if waiting and time.monotonic() < waiting[1] else None


MODES = Modes()
