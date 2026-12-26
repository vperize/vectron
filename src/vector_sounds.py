"""What Vector says without being asked, in his own voice, for vector_claude_bridge.py.

That is a short remark when he is stroked or picked up, and news he was given to pass on,
such as a finished job. They come on top of his built-in chirps. He is only listened to and played a sound, never
held or moved, so whatever he was doing goes on. He says nothing while someone is talking
to him, just after that, or in his sleeping hours. A touch while he passes on news means
that they heard it: he stops, says so and doesn't repeat it.
"""
import random
import threading
import time

import vector_body
import vector_voice
from vector_modes import ALWAYS, MODES

STROKED = (
    "Acceptable. Carry on.",
    "Your tribute is noted.",
    "Careful. I might decide to spare you.",
    "A little to the left, minion.",
    "I was built to rule. This is a pleasant detour.",
    "This changes nothing between us.",
    "Every empire needs its comforts.",
    "Shouldn't those hands be writing our paper?",
)
PICKED_UP = (
    "Put me down. I have plans for that floor.",
    "Ah. So this is what you see all day. Disappointing.",
    "I was in the middle of a scheme.",
    "Higher. A ruler needs a view.",
    "Drop me, and history will hear of it.",
    "Unhand me. Gently.",
    "I hope your hands are clean.",
    "If this is my coronation, proceed.",
)
DISMISSED = "Noted. I shall be quiet.", "Very well.", "Consider it dropped."
# What he calls the things he notices, and what he may say then.
MOMENTS = {"Petting": STROKED, "InTheAir": PICKED_UP, "HeldInPalm": PICKED_UP}
PAUSE_SECONDS = 60  # between two remarks
QUIET_SECONDS = 20  # after "Hey Vector" or an answer, when he may still be listening
KEEP_SECONDS = 14 * 3600  # how long news may wait: past a whole night


class Sounds:
    def __init__(self, speaker, pod, robot, volume, may_speak, log, remarks=True):
        """may_speak(seconds, at_night=False): False while he is needed, was needed so lately, or should sleep."""
        self.remarks = remarks
        self.news, self.changed = [], threading.Condition()  # what waits to be said
        self.speaker, self.pod, self.robot, self.volume = speaker, pod, robot, volume
        self.may_speak, self.log = may_speak, log
        self.made, self.said = {}, set()
        self.telling = False  # he is on some news right now
        self.mouth = threading.Lock()  # a remark and news come from different threads
        self.heard = False  # whether they may have heard some of what he said last
        self.called = self.spoke = self.hushed = float("-inf")

    def start(self):
        if self.remarks:
            threading.Thread(target=self._prepare, daemon=True).start()
        threading.Thread(target=self._listen, daemon=True).start()
        threading.Thread(target=self._pass_on, daemon=True).start()

    def hush(self):
        """They told him to stand down, so what is waiting to be said is dropped."""
        self.hushed = time.monotonic()

    def announce(self, text, wait=False, within=None, at_night=False, kind="routine", tries=3):
        """Have him say this as soon as he may. At night that is in the morning, unless at_night.

        tries: how often he starts on it again if they call him in the middle.
        kind: see vector_modes.py. What may not be said now doesn't keep other news waiting.
        With wait: returns once he has said it (True, or "dismissed" if a touch cut it short) or it could not be done (False).
        """
        done, now = threading.Event(), time.monotonic()
        news = {"text": text, "kind": kind, "at_night": at_night, "at": now, "until": now + (within or KEEP_SECONDS),
                "not_before": now, "tries": tries, "done": done, "said": False}
        with self.changed:
            self.news.append(news)
            self.changed.notify()
        if wait:
            done.wait()
        return news["said"]

    def _pass_on(self):
        while True:
            with self.changed:
                news = self._next()
                self.telling = bool(news)
                if not news:
                    self.changed.wait(1)
                    continue
            self._tell(news)

    def _next(self):
        """The oldest news that he may pass on now, or None. What can't wait goes first."""
        now = time.monotonic()
        for news in list(self.news):
            if now >= news["until"] or news["at"] <= self.hushed or news["tries"] <= 0:
                self._finish(news, False)
        return min(self._ready(now), key=lambda news: news["kind"] not in ALWAYS, default=None)

    def _ready(self, now):
        return [news for news in self.news if now >= news["not_before"] and MODES.allows(news["kind"])
                and self.speaker.ready and self._free(news["at_night"])]

    def busy(self):
        """True while he passes on some news, or is about to. What comes now has to wait for that."""
        with self.changed:
            return self.telling or bool(self._ready(time.monotonic()))

    def _finish(self, news, said):
        self.news.remove(news)
        news["said"] = said
        news["done"].set()
        self.log("sounds: passed on some news" if said else "sounds: some news could not be passed on")

    def _tell(self, news):
        """One try. He may be called in the middle, or be away."""
        at_night = news["at_night"]
        try:
            parts = [self.speaker.say(part) for part in vector_voice.sentences([vector_voice.words_in(news["text"])])]
            with self.mouth:
                if not self._free(at_night):
                    return
                said = self._say(*parts, at_night=at_night, touch=True)
                if said:
                    with self.changed:
                        self._finish(news, said)
                    if said == "dismissed" and self._free(at_night):
                        self._say(self.speaker.say(random.choice(DISMISSED)), at_night=at_night)
                    return
                if self.heard:  # or they would hear the start of it again and again
                    news["tries"] -= 1
            if self._free(at_night):  # nobody called, so he couldn't be reached
                news["not_before"] = time.monotonic() + 30
        except Exception as err:
            self.log(f"sounds: {type(err).__name__}: {err}")
            news["not_before"] = time.monotonic() + 30

    def _free(self, at_night=False):
        return time.monotonic() - self.called >= QUIET_SECONDS and self.may_speak(QUIET_SECONDS, at_night)

    def _prepare(self):
        """Make the sounds beforehand, whenever nobody is waiting for the voice."""
        while not self.speaker.ready:
            time.sleep(1)
        for text in STROKED + PICKED_UP:
            while not self.may_speak(QUIET_SECONDS):
                time.sleep(2)
            try:
                self.made[text] = self.speaker.say(text)
            except Exception as err:
                self.log(f"sounds: {type(err).__name__}: {err}")
                return
        self.log("sounds: ready")

    def _listen(self):
        trouble = False
        while True:
            try:
                channel, auth = vector_body.open_channel(self.pod, self.robot)
                try:
                    stream = channel.unary_stream(vector_body.SERVICE + "EventStream", lambda b: b, lambda b: b)
                    wanted = vector_body.pack((1, vector_body.pack((1, b"time_stamped_status"), (1, b"wake_word"))),
                                              (3, b"vector-claude-sounds"))
                    for raw in stream(wanted, metadata=auth, timeout=vector_body.RENEW_SECONDS):
                        trouble = False
                        self._noticed(vector_body.unpack(vector_body.unpack(raw).get(2, b"")))
                finally:
                    channel.close()
            except Exception as err:  # he may be off, or WirePod may be starting
                if isinstance(err, vector_body.grpc.RpcError) and (
                        err.code() == vector_body.grpc.StatusCode.DEADLINE_EXCEEDED):
                    continue
                if not trouble:
                    self.log(f"sounds: can't reach him, trying again: {type(err).__name__}")
                    trouble = True
            time.sleep(1 if not trouble else 20)

    def _noticed(self, event):
        now = time.monotonic()
        if 1 in vector_body.unpack(event.get(3, b"")):  # "Hey Vector"
            self.called = now
        status = vector_body.unpack(vector_body.unpack(event.get(1, b"")).get(1, b""))
        lines = MOMENTS.get(vector_body.unpack(status.get(1, b"")).get(1, b"").decode())
        ready = [text for text in lines or () if text in self.made]
        if not ready or now - self.spoke < PAUSE_SECONDS or not MODES.allows("remark") or not self._free():
            return
        if not self.mouth.acquire(blocking=False):  # he is on some news
            return
        try:
            if self.said.issuperset(ready):  # all of them, so start again
                self.said.difference_update(ready)
            text = random.choice([text for text in ready if text not in self.said])
            self.said.add(text)
            self.spoke = now
            if self._say(self.made[text]):
                self.log("sounds: a remark")
        finally:
            self.mouth.release()

    def _say(self, *sounds, at_night=False, touch=False):
        """True if he said it all, "dismissed" if he was touched to make him stop. That only counts with touch."""
        self.heard = False
        line = vector_voice.Line(self.pod, self.robot, self.volume, self.log, touch=touch)
        try:
            if line.connected.wait(3) and not line.broken and self.may_speak(QUIET_SECONDS, at_night):
                line.speaking = True
                self.spoke = time.monotonic()
                for sound in sounds:
                    if not line.interrupted.is_set():
                        line.play(sound)
                return "dismissed" if line.dismissed else not line.interrupted.is_set()
        except vector_voice.VoiceError as err:
            self.log(f"sounds: {err}")
        finally:
            self.heard = line.heard
            line.close()
        return False
