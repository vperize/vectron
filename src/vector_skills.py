"""What an add-on skill may do with Vector outside a question, for vector_claude_bridge.py.

Each skill is a file named vector_<name>.py next to this one, switched on by its name in
BRIDGE_SKILLS. docs/SKILLS.md describes what such a file holds. It gets one Access object.

His own life comes first. A skill can only take hold of him when nobody needs him, he isn't
supposed to be asleep and his battery isn't low. It loses him as soon as someone speaks to
him or lifts him, and always after a fixed time. A touch only ends the move he is making.
"""
import contextlib
import random
import threading
import time

import vector_body
from vector_modes import MODES

ASLEEP = 0x400  # the status bit he sets while he sleeps
MOST_SECONDS, MOST_CM, MOST_ACTIONS = 180, 1000, 60
TELL_SECONDS = 20  # the longest he is held to say something with a gesture
KEEP_SECONDS = 14 * 3600  # how long news may wait: past a whole night
HOME_SECONDS = 120  # the longest he drives to get back on his charger, in at most so many tries
HOME_TRIES = 4
HOME_PATIENCE = 300  # and how long he may be kept from it, by questions or a lost connection
LOST = "I can't get back on my charger. Put me on it, please."
LIFTED = "Unhand me. I was in the middle of something.", "I was driving. Rude.", "And there goes my plan."


class Own(str):
    """What a tool in FROM_OUTSIDE returns when nothing in it comes from outside this time."""


class Busy(vector_body.BodyError):
    """Another part of this program has hold of him."""


class Access:
    def __init__(self, pod, robot, say, free, ask, log, night=lambda: False):
        self.night = night  # True in his sleeping hours, when he says nothing unasked
        self.pod, self.robot, self.free, self.ask, self.log = pod, robot, free, ask, log
        self._say = say
        self.moves = False  # whether he may be moved for news
        self.speaking = lambda: False  # True while he passes on other news
        self.events = None  # today's calendar: events() -> [(when, what, whether it takes all day)], if there is one
        self.setting = lambda name: ""  # what bridge_config.json says
        self.bar = False  # whether they want the bar on the screen
        self.stood_down = float("-inf")
        self._one = threading.Lock()
        self._held = None
        self._trip = None  # the drive back to his charger that is due, if any

    def say(self, text, wait=False, within=None, kind="routine", tries=3):
        """Have him say something as soon as it suits. With wait: returns True once he has said it.

        within: seconds after which it is no longer worth saying.
        tries: how often he starts on it again if they call him in the middle.
        kind: what it is about. In deep focus only the kinds in vector_modes.ALWAYS don't wait.
        """
        return self._say(text, wait, within, kind=kind, tries=tries)

    def tell(self, text, gesture, kind="routine", within=None):
        """say() with wait, and with one of the gestures in vector_body.py if he can be moved just then.

        text: or a function that returns it, if it may be out of date by the time he gets to say it.
        Returns "dismissed" if they touched him to make him stop.
        """
        words = text if callable(text) else lambda: text
        began = time.monotonic()
        until = began + (within or KEEP_SECONDS)
        while self.moves and time.monotonic() < until and self.stood_down < began:
            if not (self.free(20) and MODES.allows(kind)) or self.speaking():  # the words would come long after the gesture
                time.sleep(1)
                continue
            try:
                if self.status()["asleep"]:
                    raise vector_body.BodyError("he is asleep, and might wander off once he is up")
                with self.body(seconds=TELL_SECONDS, cm=1, actions=5) as body:
                    body.run(gesture, {})
                    said = self.say(words(), wait=True, within=TELL_SECONDS / 2, kind=kind)
                if said:
                    return said
            except Busy:  # with other news that came at the same moment
                time.sleep(1)
                continue
            except vector_body.BodyError as err:  # then without it
                self.log(f"news without a gesture: {err}")
            break
        if self.stood_down >= began:
            return False
        return self.say(words(), wait=True, within=max(1, until - time.monotonic()), kind=kind)

    def stand_down(self):
        self.stood_down = time.monotonic()
        self.stay_out()

    def bring_home(self):
        """A question took him off his charger, so he drives back as soon as nobody needs him. Returns at once."""
        self._trip = trip = object()  # the latest one counts
        threading.Thread(target=self._go_home, args=(trip,), daemon=True).start()

    def stay_out(self):
        """No drive back, because they want something else of him."""
        self._trip = None

    def _go_home(self, trip):
        """He may stand on a table, so nothing here gives up before he is back, someone has him, or he has said that he can't."""
        until, left, tries = time.monotonic() + HOME_PATIENCE, HOME_SECONDS, 0
        while self._trip is trip and time.monotonic() < until and tries < HOME_TRIES and left >= 5:
            if not self.free(3, True):
                time.sleep(0.5)
                continue
            try:
                with self.body(seconds=left + 15, cm=1, actions=3, quiet_for=3, home=True) as body:
                    began = time.monotonic()
                    text = body.run("go_to_charger", {"seconds": left})[0]["text"]
                    left -= time.monotonic() - began
                    if body.state.on_charger or body.lifted.is_set() or "touched" in text:  # or someone is with him
                        self.log("home: " + ("back on his charger" if body.state.on_charger else "someone stopped him"))
                        return
                    tries += not body.closed  # if someone needs him, he goes on afterwards
            except vector_body.BodyError as err:  # he may still be speaking, or be out of reach
                self.log(f"home: {err}")
            time.sleep(3)
        if self._trip is trip:
            self.log("home: he could not get back on his charger")
            self._say(LOST, False, 600, at_night=True, kind="asked")

    def touched(self, seconds):
        """Watch him for so long. True as soon as someone strokes or lifts him."""
        until = time.monotonic() + seconds
        try:
            channel, auth = self.connect()
            try:
                stream = channel.unary_stream(vector_body.SERVICE + "EventStream", lambda b: b, lambda b: b)
                wanted = vector_body.pack((1, vector_body.pack((1, b"robot_state"))), (3, b"vector-claude-touch"))
                usual, touches = None, 0
                for raw in stream(wanted, metadata=auth, timeout=seconds):
                    event = vector_body.unpack(vector_body.unpack(raw).get(2, b""))
                    if 10 in event:
                        touch = vector_body.unpack(vector_body.unpack(event[10]).get(17, b"")).get(1, 0)
                        lifted = vector_body.State(event[10]).off_ground
                        if usual is None:
                            usual, held = touch, lifted
                        touches = touches + 1 if touch > usual + 50 else 0
                        if touches > 5 or lifted and not held:
                            return True
                        held = lifted
            finally:
                channel.close()
        except (vector_body.BodyError, vector_body.grpc.RpcError):  # the time is up, or he is out of reach
            pass
        time.sleep(max(0, until - time.monotonic()))
        return False

    def connect(self):
        """(gRPC channel, sign-in details for each call). Close the channel afterwards."""
        return vector_body.open_channel(self.pod, self.robot)

    @contextlib.contextmanager
    def body(self, seconds=60, cm=300, actions=15, quiet_for=20, home=False):
        """Take hold of him for a moment: `with vector.body() as body: body.run("turn", {"degrees": 90})`.

        Raises BodyError if he can't be had now. After it is lost, every further call to run
        raises BodyError or says why he stopped. home: he goes to his charger, which he may at night and with a low battery.
        """
        def free():
            return self.free(quiet_for, True) if home else self.free(quiet_for)
        if not self._one.acquire(blocking=False):
            raise Busy("he is busy with something else")
        try:
            if not free():
                raise vector_body.BodyError("someone needs him, or it is his time to sleep")
            held = vector_body.Turn(self.pod, self.robot, self.log, min(seconds, MOST_SECONDS), min(cm, MOST_CM),
                                    min(actions, MOST_ACTIONS))
            held.murmur = self.say
            self._held = held
            try:
                if held.run("status", {})[0]["text"].startswith("Battery low") and not home:
                    raise vector_body.BodyError("his battery is low")
                if not free():  # someone called or asked him while this took hold of him
                    raise vector_body.BodyError("someone needs him")
                yield held
            finally:
                self._held = None
                held.close()
                if held.lifted.is_set():
                    self.say(random.choice(LIFTED), within=20, kind="asked")
        finally:
            self._one.release()

    def status(self):
        """What he is up to right now: {"on_charger", "charging", "held", "touched", "asleep"}, each True or False."""
        channel, auth = self.connect()
        try:
            stream = channel.unary_stream(vector_body.SERVICE + "EventStream", lambda b: b, lambda b: b)
            wanted = vector_body.pack((1, vector_body.pack((1, b"robot_state"))), (3, b"vector-claude-skill"))
            for raw in stream(wanted, metadata=auth, timeout=5):
                event = vector_body.unpack(vector_body.unpack(raw).get(2, b""))
                if 10 in event:
                    state = vector_body.State(event[10])
                    return {"on_charger": state.on_charger, "charging": state.charging, "held": state.off_ground,
                            "touched": state.touched, "asleep": bool(vector_body.unpack(event[10]).get(15, 0) & ASLEEP)}
            raise vector_body.BodyError("he is not sending sensor updates")
        except vector_body.grpc.RpcError as err:
            raise vector_body.BodyError(f"he can't be reached: {err.code().name}") from None
        finally:
            channel.close()

    def holding(self):
        return self._held is not None

    def let_go(self):
        """Someone needs him now."""
        held = self._held
        if held:
            held.close()

    def listen(self, names, callback):
        """Call callback(fields) for each of his events with these names, for as long as this runs.

        `fields` is the Event message as vector_body.unpack gives it. He is only listened to.
        """
        wanted = vector_body.pack((1, vector_body.pack(*((1, name.encode()) for name in names))),
                                  (3, b"vector-claude-skill"))
        threading.Thread(target=self._listen, args=(wanted, callback), daemon=True).start()

    def _listen(self, wanted, callback):
        while True:
            pause = 20  # he may be off, or WirePod may be starting
            try:
                channel, auth = self.connect()
                try:
                    stream = channel.unary_stream(vector_body.SERVICE + "EventStream", lambda b: b, lambda b: b)
                    for raw in stream(wanted, metadata=auth, timeout=vector_body.RENEW_SECONDS):
                        try:
                            callback(vector_body.unpack(vector_body.unpack(raw).get(2, b"")))
                        except Exception as err:  # a fault in one event must not end the rest
                            self.log(f"skill: {type(err).__name__}")
                finally:
                    channel.close()
                pause = 1
            except vector_body.grpc.RpcError as err:
                if err.code() == vector_body.grpc.StatusCode.DEADLINE_EXCEEDED:
                    pause = 0
            except Exception:  # tried again below
                pass
            time.sleep(pause)
