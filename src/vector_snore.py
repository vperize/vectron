"""No snoring all night: mutes Vector once he has slept for a while, for vector_claude_bridge.py.

The snoring is part of how he sleeps, so it can't be left out. After ten minutes asleep his
volume setting goes to mute, by day too. He gets his own volume back as soon as he wakes, hears
"Hey Vector" or has something to say.

That volume is kept in volume.json next to this file for as long as he is muted. If this program
ends in the meantime, he gets it back when it starts again.
"""
import http.client
import json
import os
import socket
import ssl
import threading
import time

import vector_body
from vector_sleep import ASLEEP

SAVED_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "volume.json")
MUTE_SECONDS = 600  # how long he has to be asleep first
STIR_SECONDS = 180  # awake for less than this, he only stirred
LOUD_SECONDS = 120  # how long he keeps his volume after saying something in his sleep
CHECK_SECONDS = 60
MUTE = 0  # his own scale goes from 1 to 5


class Snoring:
    def __init__(self, pod, robot, log, allowed=True):
        """allowed: False only gives him his volume back, if he was left muted."""
        self.pod, self.robot, self.log, self.allowed = pod, robot, log, allowed
        self.lock = threading.Lock()
        self.since = None  # when he fell asleep
        self.asleep_at = self.loud_at = float("-inf")
        self.usual = None  # his own volume, while he is muted
        self.unsure = True  # whether he really is
        try:
            with open(SAVED_FILE, encoding="utf-8") as source:
                self.usual = min(5, max(1, int(json.load(source)["volume"])))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError):
            self.usual = 5  # better too loud than silent for good

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def aloud(self):
        """Give him his volume back, because he is about to say something."""
        self.loud_at = time.monotonic()
        try:
            self._unmute()
        except Exception as err:  # the thread below tries again
            self.log(f"snoring: still muted: {type(err).__name__}: {err}")

    def _run(self):
        trouble = False
        while self.allowed or self.usual:
            try:
                if not self.allowed:
                    self._unmute()
                elif self.usual:
                    self._follow()
                else:
                    self._look()
                    if self.usual:  # follow him from now on
                        continue
                trouble = False
            except Exception as err:  # he may be off, or WirePod may be starting
                if not trouble:
                    self.log(f"snoring: can't reach him, trying again: {type(err).__name__}: {err}")
                trouble = True
            time.sleep(CHECK_SECONDS if not self.usual else 5 if trouble else 1)

    # Watching him

    def _events(self, seconds):
        """His sensor updates, and when he is called: (asleep or None, called)."""
        channel, auth = vector_body.open_channel(self.pod, self.robot)
        try:
            events = channel.unary_stream(vector_body.SERVICE + "EventStream", lambda b: b, lambda b: b)
            wanted = vector_body.pack((1, vector_body.pack((1, b"robot_state"), (1, b"wake_word"))),
                                      (3, b"vector-claude-snoring"))
            for raw in vector_body.lively(events(wanted, metadata=auth, timeout=seconds)):
                event = vector_body.unpack(vector_body.unpack(raw).get(2, b""))
                state = vector_body.unpack(event[10]) if 10 in event else None
                yield (bool(state.get(15, 0) & ASLEEP) if state is not None else None,
                       1 in vector_body.unpack(event.get(3, b"")))
        except vector_body.grpc.RpcError as err:
            if err.code() != vector_body.grpc.StatusCode.DEADLINE_EXCEEDED:
                raise
        finally:
            channel.close()

    def _look(self):
        """See whether he sleeps, and mute him if he has done so for long enough."""
        events = self._events(10)
        try:
            asleep = next((asleep for asleep, _ in events if asleep is not None), False)
        finally:
            events.close()
        now = time.monotonic()
        if not asleep:
            return
        if self.since is None or now - self.asleep_at > STIR_SECONDS:
            self.since = now
        self.asleep_at = now
        if now - self.since >= MUTE_SECONDS and now - self.loud_at >= LOUD_SECONDS:
            self._mute()

    def _follow(self):
        """While he is muted, wait until he wakes or is called. If muting him failed, try that again after a while."""
        tried = time.monotonic()
        for asleep, called in self._events(600):
            if not self.usual:  # he had something to say
                return
            if asleep:
                self.asleep_at = time.monotonic()
                if self.unsure and self.asleep_at - tried >= CHECK_SECONDS and not called:
                    tried = self.asleep_at
                    self._mute()
            if called or asleep is False:
                self.loud_at = time.monotonic()
                self._unmute()
                return

    # His volume

    def _mute(self):
        with self.lock:
            volume = self._volume()
            if volume == MUTE:  # they like him silent, or the last request reached him late
                self.unsure = False
                return
            if time.monotonic() - self.loud_at < LOUD_SECONDS:  # needed since this was decided
                return
            with open(SAVED_FILE + ".new", "w", encoding="utf-8") as out:
                json.dump({"volume": volume}, out)
            os.replace(SAVED_FILE + ".new", SAVED_FILE)
            self.usual, self.unsure = volume, True  # stays if this fails, because the request can still reach him late
            self._set(MUTE)
            self.unsure = False
        self.log("snoring: muted")

    def _unmute(self):
        with self.lock:  # so if he is being muted right now, this comes after it
            if not self.usual:
                return
            self._give_back()
        self.log("snoring: he has his volume back")

    def _give_back(self):
        if self._volume() == MUTE:  # otherwise someone has changed it since
            self._set(self.usual)
        self.usual = None
        os.remove(SAVED_FILE)

    def _volume(self):
        for _ in range(4):  # now and then he answers with something other than his settings
            for part in self._ask("/v1/pull_jdocs", {"jdoc_types": [0]}).get("named_jdocs", ()):
                settings = json.loads(part["doc"]["json_doc"])
                if "master_volume" in settings:
                    return int(settings["master_volume"])
            time.sleep(0.3)
        raise vector_body.BodyError("Vector did not tell his volume")

    def _set(self, volume):
        self._ask("/v1/update_settings", {"settings": {"master_volume": volume}})
        if self._volume() != volume:
            raise vector_body.BodyError("Vector did not change his volume")

    def _ask(self, path, what):
        """Ask Vector himself, by name rather than by number, because the numbers differ between his versions."""
        host, token, cert, name = vector_body.find_robot(self.pod, self.robot)
        context = ssl.create_default_context(cadata=cert.decode())
        context.minimum_version = ssl.TLSVersion.TLSv1_2  # as Python does by itself since 3.10
        context.verify_flags &= ~ssl.VERIFY_X509_STRICT  # his certificate is simpler than Python 3.13 asks for
        address, port = host.rsplit(":", 1)
        with socket.create_connection((address, int(port)), timeout=5) as plain:
            with context.wrap_socket(plain, server_hostname=name) as safe:
                connection = http.client.HTTPConnection(name)
                connection.sock = safe
                connection.request("POST", path, json.dumps(what), {
                    "Authorization": "Bearer " + token, "Content-Type": "application/json", "Connection": "close"})
                reply = connection.getresponse()
                body = reply.read()
        if reply.status != 200:
            raise vector_body.BodyError(f"Vector answered {reply.status} to {path}")
        return json.loads(body)
