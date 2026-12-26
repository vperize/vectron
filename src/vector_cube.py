"""Vector's cube as his Command Core, and focus sessions, for vector_claude_bridge.py.

While it is on, the side that faces up sets the mode, see vector_modes.py:
  as usual     standard (amber)
  face down    deep focus (crimson): he only passes on what can't wait
  on its side  rapid capture (violet)

  one tap     standard: he says what is next on the list. Deep focus: how long it has been.
              Rapid capture: he listens, and what you say is saved as a note
              While the cube pulses amber, changes from a job are waiting, and a tap shows them.
              Nothing here can save those: that takes a click on the computer
  two taps    start a focus session, or end it
  three taps  he listens, as if you had said "Hey Vector, I have a question"

It is only on for as long as someone asked for. The cube's radio never rests while it is
connected, which would empty its small battery in a matter of days. Neither the connection nor
the taps hold Vector or move him. He only hears when the cube is turned, not how it lies when
he connects, so he starts in standard.

Tasks are the ones he took down with vector_work.py. Nothing is kept in a file here, so a
restart of this computer ends the remote and the session.
"""
import re
import threading
import time

import vector_body
import vector_learn
import vector_work
from vector_modes import CAPTURE, DEEP, MODES, STANDARD

ON_MINUTES, MOST_MINUTES = 240, 600
FOCUS_MINUTES, MOST_FOCUS = 25, 120
TAP_SECONDS = 0.9  # after the last tap, before he counts them
SHAKE_SECONDS = 1.5  # moved for longer than this, it is being carried or pushed and not tapped
RENEW_SECONDS = 40  # he drops the cube a minute after he was last asked to hold on to it
CONNECT_SECONDS = 15
SAY_WITHIN = 25  # what is next is of no use later than this
BELL_WITHIN = 300
STILL_SECONDS = 1  # this long on another side before it counts
SHOW_SECONDS = 5  # the colour goes out after this, to spare the cube's battery
LOOK_SECONDS = 5  # how often to see whether changes are waiting
NOTE_SECONDS = 15  # from the tap until what they said has arrived
SIDES = {6: STANDARD, 5: DEEP}  # UpAxis Z_POSITIVE and Z_NEGATIVE. The other four are its sides
COLOURS = {DEEP: 0xFF0014FF, STANDARD: 0xFF6000FF, CAPTURE: 0x8000FFFF}  # red, green, blue, and always FF
WORDS = {DEEP: "Deep focus. I will hold my tongue.", STANDARD: "Standard mode. I may speak again.",
         CAPTURE: "Rapid capture. One tap, and I take it down."}


class CubeError(Exception):
    """Something Claude should be told about in plain words."""


def minutes_left(until):
    left = max(1, round((until - time.monotonic()) / 60))
    return f"{left} minute{'s' * (left != 1)}"


class Focus:
    def __init__(self):
        self.vector = None
        self.lock = threading.RLock()
        self.until, self.about, self.minutes = None, "", 0
        self.ended = threading.Event()

    def start(self, minutes=FOCUS_MINUTES, about=""):
        minutes, about = max(1, min(MOST_FOCUS, round(float(minutes)))), " ".join(str(about or "").split())[:100]
        if self.vector.night():
            raise CubeError("it is the time you sleep, so you could not tell them when it is over")
        if vector_learn.private(about):
            raise CubeError("this may be about a patient, so it was not started. They can start one without saying what for")
        with self.lock:
            if self.until:
                raise CubeError(f"a session is running already, with {minutes_left(self.until)} left")
            self.until, self.about, self.minutes = time.monotonic() + minutes * 60, about, minutes
            self.ended = threading.Event()
            MODES.session = True
        threading.Thread(target=self._wait, args=(self.ended, self.until), daemon=True).start()
        return f"A focus session of {minutes} minutes has started" + (f", for: {about}" if about else "") + ". You will tell them when it is over."

    def end(self):
        with self.lock:
            if not self.until:
                return "No focus session is running."
            left, self.until = minutes_left(self.until), None
            MODES.session = False
            self.ended.set()
        return f"The focus session is ended, with {left} to go."

    def check(self):
        with self.lock:
            if not self.until:
                return "No focus session is running."
            return f"{minutes_left(self.until)} left in the focus session" + (f", for {self.about}." if self.about else ".")

    def _wait(self, ended, until):
        while time.monotonic() < until:
            if ended.wait(min(5, max(0.05, until - time.monotonic()))):  # in short steps, in case the computer slept
                return
        with self.lock:
            if ended.is_set():
                return
            minutes, self.until = self.minutes, None
            MODES.session = False
        self.vector.say(f"That's your {minutes} minutes done. Take a break, you've earned it.", within=BELL_WITHIN, kind="asked")


class Remote:
    def __init__(self, focus):
        self.vector, self.focus = None, focus
        self.lock = threading.Lock()  # around switching it on and off
        self.until = self.thread = None
        self.off = threading.Event()
        self.taps, self.tapped_at, self.moving_since = 0, 0.0, None
        self.cube = 0  # its number
        self.side, self.turned_at = None, 0.0  # the side it was turned to, until that counts
        self.lit, self.show_until = None, 0.0
        self.ready, self.seen = None, None  # changes that wait for a click, and those they were shown already

    # What the tool does

    def switch(self, action, minutes=ON_MINUTES):
        if action == "check":
            return f"The cube remote is on for {minutes_left(self.until)} more." if self.until else "The cube remote is off."
        with self.lock:
            if action == "off":
                if not self.until:
                    return "The cube remote is off already."
                self.off.set()
                return "The cube remote is off."
            if action != "on":
                raise CubeError("the action must be on, off or check")
            minutes = max(1, min(MOST_MINUTES, round(float(minutes))))
            if self.vector.night():
                raise CubeError("it is the time you sleep, so the remote stays off until the morning")
            if self.until and not self.off.is_set():
                self.until = time.monotonic() + minutes * 60
                return f"The cube remote is on, now for {minutes} minutes."
            if self.thread:
                self.thread.join(10)  # it lets go of the cube, so not after this has taken it
                if self.thread.is_alive():
                    raise CubeError("you are still letting go of the cube, so they can try again in a minute")
            channel, auth = self.vector.connect()
            try:
                if not self._connect(channel, auth):
                    raise CubeError("the cube did not answer. It may be too far away, or its battery may be empty")
                battery = self._battery(channel, auth)
            except Exception:
                channel.close()
                raise
            self.off = threading.Event()
            self.taps, self.moving_since, self.side, self.lit = 0, None, None, None
            self.show_until = time.monotonic() + SHOW_SECONDS
            self.until = time.monotonic() + minutes * 60
            self.thread = threading.Thread(target=self._run, args=(channel, auth, self.off), daemon=True)
            self.thread.start()
        return (f"Your cube, the Command Core, is on for {minutes} minutes. Face down is deep focus, on its side is rapid capture, "
                "upright is standard. One tap: what is next, or in rapid capture a note. Two taps: a focus session. Three "
                "taps: you listen." + battery)

    # Talking to him about the cube

    def _call(self, channel, auth, method, request=b"", seconds=5):
        stub = channel.unary_unary(vector_body.SERVICE + method, lambda b: b, lambda b: b)
        return vector_body.unpack(stub(request, metadata=auth, timeout=seconds))

    def _connect(self, channel, auth):
        try:
            reply = self._call(channel, auth, "ConnectCube", seconds=CONNECT_SECONDS)
            self.cube = reply.get(3, self.cube)
            return reply.get(2) == 1
        except vector_body.grpc.RpcError:
            return False

    def _battery(self, channel, auth):
        try:
            cube = self._call(channel, auth, "BatteryState").get(7)
        except vector_body.grpc.RpcError:
            return ""
        if cube is None or vector_body.unpack(cube).get(1, 0) != 0:
            return ""
        return " Its battery is low, so tell them it needs a new one soon."

    def _light(self, channel, auth, colour, pulse=False):
        """One colour on all four corners, or none (0)."""
        def four(value):  # a list of numbers, as protobuf packs it
            return vector_body.varint(value) * 4
        on, off, fade = (400, 1600, 300) if pulse else (1000, 0, 0)
        self._call(channel, auth, "SetCubeLights", vector_body.pack(
            (1, self.cube), (2, four(colour)), (3, four(0 if pulse else colour)), (4, four(on)), (5, four(off)),
            (6, four(fade)), (7, four(fade)), (8, four(0)), (12, 1)))  # 12: the corners stay where they are

    # In the background

    def _turned(self, now):
        """See whether it lies on another side for good."""
        still = not self.moving_since or now - self.moving_since > 5 * STILL_SECONDS  # it may not say that it stopped
        if self.side and still and now - self.turned_at >= STILL_SECONDS:
            mode, self.side = SIDES.get(self.side, CAPTURE), None
            self.show_until = now + SHOW_SECONDS
            if MODES.set(mode):
                self.vector.log(f"cube: {mode}")
                self.vector.say(WORDS[mode], within=10, kind="asked")

    def _shine(self, now, channel, auth):
        pulse = self.ready and self.ready != self.seen and MODES.mode != CAPTURE
        wanted = (COLOURS[STANDARD], True) if pulse and now > self.show_until else (
            COLOURS[MODES.mode] if now < self.show_until else 0, False)
        if wanted != self.lit:
            self.lit = wanted
            try:
                self._light(channel, auth, *wanted)
            except vector_body.grpc.RpcError:
                self.vector.log("cube: its lights could not be set")

    def _run(self, channel, auth, off):
        """Hold on to the cube and count the taps, until it is switched off, time is up or it is night."""
        events = threading.Thread(target=self._listen, args=(channel, auth), daemon=True)
        events.start()
        renew_at, look_at, words = time.monotonic() + RENEW_SECONDS, 0.0, ""
        try:
            while not off.is_set():
                now = time.monotonic()
                if now > self.until:
                    words = "The cube remote is off now. Ask me if you want it back."
                    break
                if self.vector.night():
                    break
                if not events.is_alive():
                    words = "I lost my cube, so the remote is off."
                    break
                if now >= renew_at:
                    renew_at = now + RENEW_SECONDS
                    if not self._connect(channel, auth) and not self._connect(channel, auth):
                        words = "I lost my cube, so the remote is off."
                        break
                if self.taps and now - self.tapped_at >= TAP_SECONDS:
                    taps, self.taps = self.taps, 0
                    threading.Thread(target=self._act, args=(taps, channel, auth), daemon=True).start()
                self._turned(now)
                if now >= look_at:
                    look_at, self.ready = now + LOOK_SECONDS, vector_work.waiting()
                self._shine(now, channel, auth)
                time.sleep(0.05)
        except Exception as err:
            self.vector.log(f"cube: {type(err).__name__}")
        finally:
            self.until = None
            MODES.set(STANDARD)  # or he would stay silent with no way to see why
            MODES.expect(None, 0)
            for leave in lambda: self._light(channel, auth, 0), lambda: self._call(channel, auth, "DisconnectCube"):
                try:
                    leave()
                except vector_body.grpc.RpcError:
                    pass
            channel.close()
            self.vector.log("cube: remote off")
        if words:
            self.vector.say(words, within=SAY_WITHIN)

    def _listen(self, channel, auth):
        """Notice taps. Ends when he can't be reached or has lost the cube."""
        stream = channel.unary_stream(vector_body.SERVICE + "EventStream", lambda b: b, lambda b: b)
        wanted = vector_body.pack((1, vector_body.pack((1, b"object_event"))), (3, b"vector-claude-cube"))
        try:
            for raw in stream(wanted, metadata=auth):
                event = vector_body.unpack(vector_body.unpack(vector_body.unpack(raw).get(2, b"")).get(7, b""))
                now = time.monotonic()
                if 3 in event:
                    self.moving_since = self.moving_since or now
                elif 4 in event:
                    self.moving_since = None
                elif 5 in event:
                    self.side, self.turned_at, self.taps = vector_body.unpack(event[5]).get(3), now, 0
                elif 6 in event:
                    self.taps, self.tapped_at = self.taps + 1, now
                elif 8 in event:
                    return
                if self.moving_since and now - self.moving_since > SHAKE_SECONDS:
                    self.taps = 0
        except (vector_body.grpc.RpcError, ValueError):
            pass

    def _act(self, taps, channel, auth):
        try:
            if not self.vector.free(0):
                return  # he is answering someone, or it is night
            self._call(channel, auth, "FlashCubeLights")  # the cube shows that he got it
            self.lit = None  # and then whatever it showed before
            self.vector.log(f"cube: {taps} taps")
            note = taps == 1 and MODES.mode == CAPTURE
            if taps >= 3 or note:
                MODES.expect(take_down if note else None, NOTE_SECONDS)
                self._call(channel, auth, "AppIntent", vector_body.pack((1, b"knowledge_question")))
            elif taps == 1 and self.ready and self.ready != self.seen:
                self.seen = self.ready
                vector_work.DESK.jobs("show")
                self.vector.say("The changes are on your screen. Only your click can save them.", within=SAY_WITHIN, kind="asked")
            elif taps == 2:
                if self.focus.until:
                    text = self.focus.end()
                else:
                    self.focus.start()
                    text = f"Focus time. {FOCUS_MINUTES} minutes, starting now."
                self.vector.say(text, within=SAY_WITHIN, kind="asked")
            else:
                self.vector.say(self.next_up(), within=SAY_WITHIN, kind="asked")
        except (vector_body.grpc.RpcError, OSError, ValueError, CubeError, vector_work.WorkError) as err:
            self.vector.log(f"cube: {type(err).__name__}")

    def next_up(self):
        if self.focus.until:
            return self.focus.check()
        if MODES.mode == DEEP:
            minutes = round((time.monotonic() - MODES.since) / 60)
            return f"Deep focus, for {minutes} minute{'s' * (minutes != 1)} now."
        text = vector_work.read_note_file("task").encode("utf-8", "replace").decode("utf-8")  # saved by another editor
        lines = map(str.strip, text.splitlines())
        tasks = [found[1] for found in map(vector_work.TASK_RE.match, lines) if found]
        tasks = [task for task in tasks if not vector_learn.private(task)]
        if not tasks:
            return "Nothing on your list. Tap three times if you want to add something."
        return f"Next up: {tasks[0]}." + (f" {len(tasks) - 1} more after that." if len(tasks) > 1 else "")


def take_down(words):
    """What they said after the tap for a note. Claude has no part in this."""
    if re.fullmatch(r"\W*(?:never ?mind|nothing|cancel|forget it)\W*", words, re.I):
        return "Nothing noted."
    try:
        vector_work.take_note(words)
    except vector_work.WorkError:
        return "I kept nothing. It was too long, or it sounded private."
    except OSError:
        return "I could not write that down. Look at your notes folder."
    return "Noted."


# --- What Claude is offered --------------------------------------------------

FOCUS = Focus()
REMOTE = Remote(FOCUS)


def _tool(name, purpose, required=(), **properties):
    return {"name": name, "description": purpose, "inputSchema": {
        "type": "object", "properties": properties, "required": list(required), "additionalProperties": False}}


TOOLS = [
    _tool("cube_remote", "Switch your cube, the Command Core, on or off as a remote control.", ["action"],
          action={"type": "string", "enum": ["on", "off", "check"]},
          minutes={"type": "integer", "description": f"At most {MOST_MINUTES}. Leave this out unless they say a number."}),
    _tool("focus", "A focus session: a stretch of undisturbed work that you time for them.", ["action"],
          action={"type": "string", "enum": ["start", "end", "check"]},
          minutes={"type": "integer", "description": f"At most {MOST_FOCUS}. Leave this out unless they say a number."},
          about={"type": "string", "description": "What they will work on, if they said, in a few words as you "
                 "would say it to them: your paper."}),
]
STARTS = {"cube_remote:on", "focus:start"}
CHANGES = {"cube_remote:off", "focus:end"}
SLOW = {"cube_remote"}  # finding the cube takes a few seconds


def run(name, arguments):
    """Returns text for Claude. Raises an exception with a reason in plain words."""
    try:
        if name == "cube_remote":
            return REMOTE.switch(**arguments)
        if name == "focus":
            action, rest = arguments.get("action"), {key: value for key, value in arguments.items() if key != "action"}
            if action == "start":
                return FOCUS.start(**rest)
            if action in ("end", "check"):
                return FOCUS.end() if action == "end" else FOCUS.check()
    except (TypeError, ValueError):
        pass
    raise CubeError(f"{name} was not given what it needs")


def prompt():
    return ("\n\nYour cube, the Command Core, can be a remote control: use cube_remote to switch that on or off." + (
        f" It is on now, in {MODES.mode} mode." if REMOTE.until else "") + (" A focus session is running." if FOCUS.until else ""))


def start(vector):
    FOCUS.vector = REMOTE.vector = vector


def stand_down():
    if FOCUS.until:
        FOCUS.end()
    MODES.expect(None, 0)
    REMOTE.seen, REMOTE.show_until = REMOTE.ready, 0.0  # the lights go out


def running():
    """A restart would end these without a word."""
    return bool(FOCUS.until)
