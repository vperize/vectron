"""Body controls that vector_claude_bridge.py offers Claude as tools.

Talks straight to Vector over Wi-Fi (gRPC, the same way WirePod does). WirePod
supplies his address, access token and certificate. Needs: pip install grpcio

How it keeps him safe:
- It takes "default" control of Vector, never the "override" level that WirePod
  uses for speech, because override switches off his own stop-at-an-edge reflex.
- Every move has a fixed distance or angle, so he stops by himself if this
  computer or the Wi-Fi drops out.
- While he moves, his sensors are watched from here too. He is stopped at an
  edge, at something close in front, if he is touched or lifted, or if his
  sensor updates stop arriving.
- Each question gets a limited number of moves, distance and time.
"""
import base64
import json
import math
import ssl
import struct
import threading
import time
import urllib.error
import urllib.request

import grpc

SERVICE = "/Anki.Vector.external_interface.ExternalInterface/"
DEFAULT_CONTROL = 20
FIRST_TAG = 2000001  # Vector only accepts action tags from here up to 3000000

DRIVE_MMPS = 80.0
TURN_RAD_PER_S = 1.2
MAX_ONE_DRIVE_CM = 100
MAX_ACTIONS = 15
MAX_TOTAL_CM = 300
MAX_SECONDS = 60
OBSTACLE_MM = 70
STALE_SECONDS = 1.0
RENEW_SECONDS = 300  # how long to listen for rare events in one go, because then nothing shows that he is gone
ASKED_HOME_SECONDS = 45  # for his charger while someone waits for an answer. See Access.bring_home() in vector_skills.py for more
LOST_SECONDS = 10  # without any sensor update he has left the Wi-Fi, and nothing else shows that

PICKED_UP, FALLING, ON_CHARGER, CHARGING, CLIFF, HELD = 0x8, 0x20, 0x1000, 0x2000, 0x4000, 0x10000


class BodyError(Exception):
    """Something Claude should be told about in plain words."""


# --- Just enough protobuf for the few messages used here ---------------------

def varint(value):
    value &= (1 << 64) - 1  # so that a negative number has an end
    out = bytearray()
    while True:
        value, low = value >> 7, value & 0x7F
        out.append(low | (0x80 if value else 0))
        if not value:
            return bytes(out)


def pack(*fields):
    """pack((1, 80.0), (4, 7), (2, b"...")): a float, an int or bool, or bytes per field."""
    out = b""
    for number, value in fields:
        if isinstance(value, float):
            out += varint(number << 3 | 5) + struct.pack("<f", value)
        elif isinstance(value, bytes):
            out += varint(number << 3 | 2) + varint(len(value)) + value
        else:
            out += varint(number << 3) + varint(int(value))
    return out


def unpack(data):
    """Return {field number: value}; nested messages stay as bytes."""
    fields, i = {}, 0

    def varint():
        nonlocal i
        value = shift = 0
        while True:
            byte = data[i]
            i += 1
            value |= (byte & 0x7F) << shift
            shift += 7
            if byte < 0x80:
                return value

    while i < len(data):
        key = varint()
        number, wire = key >> 3, key & 7
        if wire == 0:
            fields[number] = varint()
        elif wire == 5:
            fields[number] = struct.unpack_from("<f", data, i)[0]
            i += 4
        elif wire == 1:
            fields[number] = struct.unpack_from("<d", data, i)[0]
            i += 8
        elif wire == 2:
            size = varint()
            fields[number] = bytes(data[i:i + size])
            i += size
        else:
            raise ValueError(f"unexpected wire type {wire}")
    return fields


class State:
    """One sensor update from Vector (the RobotState message)."""

    def __init__(self, raw):
        fields = unpack(raw)
        pose, prox, touch = (unpack(fields.get(n, b"")) for n in (1, 16, 17))
        status = fields.get(15, 0)
        self.at = time.monotonic()
        self.origin, self.x, self.y = pose.get(8, 0), pose.get(1, 0.0), pose.get(2, 0.0)
        self.angle = fields.get(2, 0.0)
        self.off_ground = bool(status & (PICKED_UP | FALLING | HELD))
        self.on_charger, self.charging = bool(status & ON_CHARGER), bool(status & CHARGING)
        self.edge = bool(status & CLIFF)
        self.touched = bool(touch.get(2))
        lift_in_way = prox.get(5)
        self.ahead_mm = prox.get(1, 0) if prox.get(4) and not lift_in_way else None


# --- Finding and connecting to Vector ----------------------------------------

def _get(url):
    # Always this computer, so never go through a proxy.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=5) as reply:
        return reply.read()


def find_robot(pod, serial=""):
    """Ask WirePod for Vector's (address, token, certificate, name)."""
    try:
        info = json.loads(_get(f"{pod}/api-sdk/get_sdk_info"))
        robots = [r for r in info["robots"] if not serial or r["esn"].lower() == serial.lower()]
        if len(robots) != 1:
            raise BodyError("WirePod knows more than one Vector, so BRIDGE_ROBOT must name one"
                            if robots else "WirePod has no paired Vector")
        robot = robots[0]
        cert = _get(f"{pod}/session-certs/{robot['esn']}")
    except urllib.error.HTTPError:  # how WirePod answers before any Vector is paired
        raise BodyError("WirePod has no paired Vector") from None
    except (OSError, ValueError, KeyError, TypeError) as err:
        raise BodyError(f"WirePod did not give Vector's details: {err}") from None
    context = ssl.create_default_context(cadata=cert.decode())
    subject = context.get_ca_certs()[0]["subject"]
    name = next(value for part in subject for key, value in part if key == "commonName")
    return robot["ip_address"] + ":443", robot["guid"] or info.get("global_guid", ""), cert, name


def open_channel(pod, serial=""):
    """Connect to Vector. Returns (channel, sign-in details for each call)."""
    host, token, cert, name = find_robot(pod, serial)
    channel = grpc.secure_channel(host, grpc.ssl_channel_credentials(cert), options=(
        ("grpc.ssl_target_name_override", name), ("grpc.enable_http_proxy", 0),
        ("grpc.max_receive_message_length", 16 * 1024 * 1024)))
    try:
        grpc.channel_ready_future(channel).result(timeout=6)
    except grpc.FutureTimeoutError:
        channel.close()
        raise BodyError("Vector did not answer over Wi-Fi") from None
    return channel, (("authorization", "Bearer " + token),)


def lively(stream, seconds=LOST_SECONDS):
    """The messages of a stream with sensor updates. Raises BodyError if there are none for so long.

    If he drops off the Wi-Fi, nobody closes the connection, and one would wait for him until its time is up.
    """
    messages, over = iter(stream), threading.Event()
    waiting = [None]  # since when. What is done with a message may take its time

    def watch():
        while not over.wait(min(1, seconds / 3)):
            since = waiting[0]
            if since and time.monotonic() - since > seconds:
                over.set()
                stream.cancel()
    threading.Thread(target=watch, daemon=True).start()
    try:
        while True:
            waiting[0] = time.monotonic()
            message = next(messages, None)
            waiting[0] = None
            if message is None:
                return
            yield message
    except grpc.RpcError:
        if over.is_set():
            raise BodyError("Vector stopped sending sensor updates") from None
        raise
    finally:
        over.set()


def let_go(pod, serial=""):
    """Free him if the last connector ended in the middle of an answer.

    WirePod then holds him still for good. A release from anyone frees him, and does
    nothing if nobody holds him.
    """
    try:
        channel, auth = open_channel(pod, serial)
    except (BodyError, OSError):
        return
    try:
        stream = channel.stream_stream(SERVICE + "BehaviorControl", lambda b: b, lambda b: b)
        for _ in stream(iter([pack((1, b""))]), metadata=auth, timeout=5):
            pass
    except grpc.RpcError:
        pass
    finally:
        channel.close()


class Turn:
    """What Claude, or a skill, may do with Vector's body in one go, such as one question."""

    def __init__(self, pod, serial="", log=print, seconds=MAX_SECONDS, cm=MAX_TOTAL_CM, actions=MAX_ACTIONS):
        self.pod, self.serial, self.log = pod, serial, log
        self.max_seconds, self.max_cm, self.max_actions = seconds, cm, actions
        self.murmur = lambda text: None  # says something short while he is still busy, if he has a voice
        self.lock = threading.RLock()
        self.channel = self.state = None
        self.used = self.closed = self.control_lost = False
        self.lifted = threading.Event()  # in the middle of a move, so he makes no other
        self.granted, self.release = threading.Event(), threading.Event()
        self.updated = threading.Condition()
        self.actions, self.total_cm, self.tag = 0, 0.0, FIRST_TAG
        self.belongs_home = False  # he left his charger for this, or was asked to go there
        self.deadline = 0.0

    # Connection and control

    def _start(self, method, request, timeout):
        stub = self.channel.unary_unary(SERVICE + method, lambda b: b, lambda b: b)
        return stub.future(request, timeout=timeout, metadata=self.auth)

    def _start_move(self, method, request=b""):
        """A connection that ends by itself doesn't stop him, so it must outlast every limit that does."""
        return self._start(method, request, self.max_seconds + 5)

    def _call(self, method, request=b"", timeout=10.0):
        return unpack(self._start(method, request, timeout).result())

    def _connect(self):
        self.channel, self.auth = open_channel(self.pod, self.serial)
        threading.Thread(target=self._watch_state, daemon=True).start()
        threading.Thread(target=self._hold_control, daemon=True).start()
        if not self.granted.wait(6):
            raise BodyError("Vector would not hand over control. He may be busy, held or low on battery")
        if not self._wait_state(time.monotonic(), 3):
            raise BodyError("Vector is not sending sensor updates")

    def _watch_state(self):
        wanted = pack((1, pack((1, b"robot_state"), (1, b"wake_word"))), (3, b"vector-claude"))
        stream = self.channel.unary_stream(SERVICE + "EventStream", lambda b: b, lambda b: b)
        try:
            for raw in stream(wanted, metadata=self.auth):
                event = unpack(unpack(raw).get(2, b""))
                if 1 in unpack(event.get(3, b"")):  # "Hey Vector": someone needs him for something else
                    threading.Thread(target=self.close, daemon=True).start()
                    return
                state = event.get(10)
                if state is not None:
                    with self.updated:
                        self.state = State(state)
                        self.updated.notify_all()
        except (grpc.RpcError, ValueError):
            pass  # the stale-state check stops him

    def _hold_control(self):
        def requests():
            yield pack((2, pack((1, DEFAULT_CONTROL))))
            self.release.wait()
            yield pack((1, b""))

        stream = self.channel.stream_stream(SERVICE + "BehaviorControl", lambda b: b, lambda b: b)
        try:
            for raw in stream(requests(), metadata=self.auth):
                reply = unpack(raw)
                if 1 in reply:
                    self.control_lost = False
                    self.granted.set()
                elif 2 in reply:
                    self.control_lost = True
                    if self.release.is_set():
                        return
        except (grpc.RpcError, ValueError):
            self.control_lost = True

    def _wait_state(self, after, timeout):
        """The first sensor update newer than `after`, or None."""
        with self.updated:
            self.updated.wait_for(lambda: self.state and self.state.at > after, timeout)
            return self.state if self.state and self.state.at > after else None

    def close(self):
        """Hand Vector back. Nothing moves him after this."""
        self.closed = True  # makes a move in progress stop itself
        self.release.set()  # before the lock, because a call to him can hold that for 20 seconds
        with self.lock:
            if self.channel:
                time.sleep(0.2)  # let the release reach him before hanging up
                self.channel.close()
                self.channel = None

    def away(self):
        """True if he should still go to his charger, as far as his last sensor update tells."""
        return bool(self.belongs_home and self.state and not self.state.on_charger and not self.lifted.is_set())

    # Moving safely

    def _danger(self, forward=False, wheels=True):
        """Why he must not move right now, or None."""
        state = self.state
        if self.closed:
            return "he was let go"
        if self.lifted.is_set():
            return "he was picked up, so he makes no more moves this time"
        if time.monotonic() - state.at > STALE_SECONDS:
            return "his sensor updates stopped"
        if state.off_ground:
            return "he was picked up"
        if state.touched:
            return "someone touched his back"
        if wheels and state.edge:
            return "he sensed an edge or a drop"
        if self.control_lost:
            return "his own reflexes took over, most likely at an edge or a bump"
        if forward and state.ahead_mm is not None and state.ahead_mm < OBSTACLE_MM:
            return f"something is {state.ahead_mm / 10:.0f} cm in front of him"
        if time.monotonic() > self.deadline:
            return "the time limit ran out"
        return None

    def _danger_in_a_move(self, until, forward=False, wheels=True):
        reason = self._danger(forward, wheels)
        if self.state.off_ground:
            self.lifted.set()
        return reason or ("it took him too long" if time.monotonic() > until else None)

    def _let_him_recover(self):
        """After backing away from an edge by himself, he hands control back."""
        patience = time.monotonic() + 4
        while (self.control_lost and not self.closed and not self.state.off_ground
               and time.monotonic() < patience):
            time.sleep(0.05)

    def _action(self, method, fields, tag_field, seconds, forward=False, wheels=True):
        """Run one bounded action. Returns why it stopped early, or None."""
        self.tag += 1
        until = time.monotonic() + seconds + 4
        future = self._start_move(method, pack(*fields, (tag_field, self.tag)))
        while not future.done():
            reason = self._danger_in_a_move(until, forward, wheels)
            if reason:
                for stop, request in (("CancelActionByIdTag", pack((1, self.tag))),
                                      ("StopAllMotors", b"")):
                    try:
                        self._call(stop, request, 2)
                    except grpc.RpcError as err:
                        self.log(f"{stop} failed: {err.code()}")
                future.cancel()
                self._let_him_recover()
                return reason
            time.sleep(0.02)
        code = unpack(unpack(future.result()).get(2, b"")).get(1, 0)
        if code:
            return self._danger(forward, wheels) or f"his motors reported a problem (code {code})"
        return None

    def _leave_charger(self):
        """Only for a move that someone asked for. Edges are left to his own reflex here, because the charger has one."""
        if not self.state.on_charger:
            return
        reason = self._danger(wheels=False)
        if reason:
            raise BodyError(f"he stayed on his charger: {reason}")
        self.belongs_home = True
        future = self._start_move("DriveOffCharger")
        reason = self._until_done(future, 20, wheels=False)
        if reason:
            raise BodyError(f"he stopped on the way off his charger: {reason}")
        if unpack(future.result()).get(2) != 1:
            raise BodyError("he could not get off his charger")
        self._wait_state(time.monotonic(), 1)

    def _until_done(self, future, seconds, wheels=True):
        """Wait for one of his own drives. Returns why it was stopped early, or None."""
        until = time.monotonic() + seconds
        while not future.done():
            reason = self._danger_in_a_move(until, wheels=wheels)
            if reason:
                try:
                    self._call("StopAllMotors", b"", 2)
                except grpc.RpcError as err:
                    self.log(f"StopAllMotors failed: {err.code()}")
                future.cancel()
                return reason
            time.sleep(0.02)
        return None

    def drive(self, distance_cm):
        distance = max(-MAX_ONE_DRIVE_CM, min(MAX_ONE_DRIVE_CM, float(distance_cm)))
        left = self.max_cm - self.total_cm
        if left < 1:
            raise BodyError("he has driven as far as he may in one go")
        distance = math.copysign(min(abs(distance), left), distance)
        if abs(distance) < 1:
            raise BodyError("the distance is too small")
        self._leave_charger()
        before = self.state
        reason = self._danger(distance > 0) or self._action(
            "DriveStraight", [(1, DRIVE_MMPS), (2, distance * 10)], 4,
            abs(distance) * 10 / DRIVE_MMPS, forward=distance > 0)
        after = self._wait_state(time.monotonic() + 0.1, 1)
        moved = None  # unknown if his sensors went quiet or he lost his bearings
        if after and before.origin == after.origin:
            moved = math.hypot(after.x - before.x, after.y - before.y) / 10
        self.total_cm += abs(distance) if moved is None else moved
        way = "forward" if distance > 0 else "backward"
        if reason:
            how_far = "" if moved is None else f" after {moved:.0f} cm"
            return f"Stopped{how_far}: {reason}."
        return f"Drove {abs(distance) if moved is None else moved:.0f} cm {way}."

    def turn(self, degrees):
        angle = max(-360.0, min(360.0, float(degrees)))
        if abs(angle) < 2:
            raise BodyError("the angle is too small")
        self._leave_charger()
        # Vector takes the short way round, so a big turn goes in smaller steps.
        steps = math.ceil(abs(angle) / 120)
        for _ in range(steps):
            reason = self._danger() or self._action(
                "TurnInPlace", [(1, math.radians(angle / steps)), (2, TURN_RAD_PER_S), (3, 4.0),
                                (4, math.radians(3))], 6, math.radians(abs(angle / steps)) / TURN_RAD_PER_S)
            if reason:
                return f"Stopped part way through the turn: {reason}."
        return f"Turned {abs(angle):.0f} degrees {'left' if angle > 0 else 'right'}."

    def move_head(self, degrees):
        angle = max(-22.0, min(45.0, float(degrees)))
        reason = self._danger(wheels=False) or self._action(
            "SetHeadAngle", [(1, math.radians(angle)), (2, 4.0), (3, 10.0)], 5, 2, wheels=False)
        return f"Head not moved: {reason}." if reason else f"Head is at {angle:.0f} degrees."

    def move_lift(self, percent):
        percent = max(0.0, min(100.0, float(percent)))
        reason = self._danger(wheels=False) or self._action(
            "SetLiftHeight", [(1, 32.0 + 0.6 * percent), (2, 4.0), (3, 10.0)], 5, 2, wheels=False)
        return f"Lift not moved: {reason}." if reason else f"Lift is at {percent:.0f} percent."

    def look(self, direction="ahead"):
        angles = {"down": -15, "ahead": 5, "up": 35}
        if direction not in angles:
            raise BodyError("direction must be down, ahead or up")
        note = self.move_head(angles[direction])
        reply = self._call("CaptureSingleImage", pack((1, True)), 10)
        if not reply.get(5):
            raise BodyError("his camera returned no picture")
        return note, reply[5]

    # Gestures. Claude isn't offered these: they are for news, see Access.tell() in vector_skills.py
    # Nobody asked him to move, so none may turn his wheels: his charger may stand on a table, and he
    # doesn't know that he is on it while it has no power.

    def alert(self):
        """Crimson eyes and head up. The colour goes when he is let go."""
        self._crimson()
        return self.move_head(40)

    def proclaim(self):
        """Head and lift up, and the lift down again. On his charger only the head."""
        self._crimson()
        text = self.move_head(40)
        if self.state.on_charger:
            return text
        self.move_lift(100)
        return self.move_lift(0)

    def droop(self):
        """He hangs his head."""
        self._crimson()
        return self.move_head(-20)

    def _crimson(self):
        self._call("SetEyeColor", pack((1, 0.98), (2, 1.0)))

    def go_to_charger(self, seconds=ASKED_HOME_SECONDS):
        """Edges are left to his own reflex on the way: his charger can look like one, so he ignores them himself while he backs on."""
        if self.state.on_charger:
            return "He is already on his charger."
        self.belongs_home = True
        reason = self._danger()
        if reason:
            return f"He did not set off for his charger: {reason}."
        reason = self._until_done(self._start_move("DriveOnCharger"), min(float(seconds), self.max_seconds), wheels=False)
        if reason:
            return f"Stopped on the way to his charger: {reason}."
        after = self._wait_state(time.monotonic(), 1) or self.state
        return "He is on his charger." if after.on_charger else "He did not manage to get on his charger."

    def status(self):
        battery = self._call("BatteryState", b"")
        level = {1: "low", 2: "normal", 3: "full"}.get(battery.get(2), "unknown")
        state = self.state
        return (f"Battery {level} ({battery.get(3, 0.0):.1f} volts). "
                f"{'On' if state.on_charger else 'Off'} his charger{', charging' if state.charging else ''}. "
                f"{'Held or lifted. ' if state.off_ground else ''}"
                f"{'Edge or drop sensed. ' if state.edge else ''}"
                + (f"Something is {state.ahead_mm / 10:.0f} cm ahead." if state.ahead_mm is not None
                   else "Nothing close ahead."))

    # Called for each tool Claude uses

    def run(self, name, arguments):
        """Returns MCP content blocks. Raises BodyError with a reason in plain words."""
        if name not in TOOL_NAMES and name not in GESTURES:
            raise BodyError("there is no such control")
        with self.lock:
            if self.closed:
                raise BodyError("he has been let go, because he started speaking or someone needs him")
            self.actions += 1
            if self.actions > self.max_actions:
                raise BodyError("that was the last move allowed in one go")
            try:
                if not self.channel:
                    self.used = True
                    self.deadline = time.monotonic() + self.max_seconds
                    self._connect()
                self._let_him_recover()
                result = getattr(self, name)(**arguments)
            except grpc.RpcError as err:
                raise BodyError(f"Vector's connection failed: {err.code().name}") from None
            except BodyError:
                if not (self.granted.is_set() and self.state):  # never connected properly
                    self.close()
                raise
            except (TypeError, ValueError):
                raise BodyError("those settings don't fit this control") from None
        text, photo = result if isinstance(result, tuple) else (result, None)
        self.log(f"body: {name} {arguments} -> {text}")
        content = [{"type": "text", "text": text}]
        if photo:
            content.append({"type": "image", "mimeType": "image/jpeg",
                            "data": base64.b64encode(photo).decode()})
        return content


def _tool(name, description, **properties):
    return {"name": name, "description": description, "inputSchema": {
        "type": "object", "properties": properties, "required": [
            key for key, value in properties.items() if "default" not in value],
        "additionalProperties": False}}


TOOLS = [
    _tool("drive", "Drive straight. He stops by himself at edges and obstacles, and says so.",
          distance_cm={"type": "number", "description": "Positive is forward, negative is backward. "
                       f"At most {MAX_ONE_DRIVE_CM} either way."}),
    _tool("turn", "Turn on the spot.",
          degrees={"type": "number", "description": "Positive is left, negative is right. 180 is about-face."}),
    _tool("look", "Take a photo with your camera and see it.",
          direction={"type": "string", "enum": ["down", "ahead", "up"], "default": "ahead",
                     "description": "Use up for people's faces, down for the floor."}),
    _tool("move_head", "Tilt your head.", degrees={"type": "number", "description": "-22 (down) to 45 (up)."}),
    _tool("move_lift", "Raise or lower your lift arms.",
          percent={"type": "number", "description": "0 is down, 100 is up."}),
    _tool("go_to_charger", "Drive back onto your charger. He needs to have seen it, and it can fail."),
    _tool("status", "Read your battery, charger and distance sensors."),
]
GESTURES = {"alert", "proclaim", "droop"}
TOOL_NAMES = {tool["name"] for tool in TOOLS}

CAN_MOVE = (
    "\n\nYou can also move your own body and use your camera, with the tools drive, turn, look, move_head, "
    "move_lift, go_to_charger and status. Use them only when the person asks you to move, look or check "
    "something. Use every tool you need before you write any words, because you can't move once you start "
    "speaking or looking something up. To see something, use look instead of the getImage command. Look again "
    "after moving before you describe the view. To find something, look, turn 60 degrees and look again, up to five "
    "times, before you give up. Then say briefly what happened. If a tool says you stopped "
    "early, say so and don't push on past an edge, an obstacle or a person's touch.")
COMES_BACK = (
    " If this takes you off your charger, you drive back by yourself right after you have answered, and you go on looking for it "
    "if go_to_charger ran out of time. So only use go_to_charger if they ask for it.")
CANNOT_MOVE = (
    "\n\nYou can't drive, turn or move your head in this kind of conversation. If the person asks you to, "
    "tell them to say hey Vector and then give the whole request in one go.")
