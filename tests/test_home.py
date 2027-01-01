"""Back to his charger after a question that took him off it, with a simulated robot on this computer. No WirePod and no Claude."""
import concurrent.futures
import http.client
import json
import threading
import time
import unittest
from unittest import mock

import setup_app  # noqa: F401, first, because it decides which copy the rest comes from

import grpc

import vector_body
import vector_claude_bridge as bridge
import vector_skills
from vector_body import pack

DONE = pack((2, 1))


class Vector:
    """He stands on his charger, and says what he is asked to do in self.asked."""

    def __init__(self):
        self.on_charger, self.status, self.touched, self.low = True, 0, False, False
        self.asked, self.stopped, self.called = [], threading.Event(), threading.Event()
        self.held = 0
        self.searches = [0.1]  # how long he looks for his charger each time, and then he is on it. None: he never is
        self.server = grpc.server(concurrent.futures.ThreadPoolExecutor(30))
        one = {"DriveOffCharger": self.off, "DriveOnCharger": self.on, "TurnInPlace": self.turn, "StopAllMotors": self.stop,
               "CancelActionByIdTag": self.stop, "BatteryState": lambda *_: pack((2, 1 if self.low else 3), (3, 3.9))}
        handlers = {name: grpc.unary_unary_rpc_method_handler(work) for name, work in one.items()}
        handlers["EventStream"] = grpc.unary_stream_rpc_method_handler(self.events)
        handlers["BehaviorControl"] = grpc.stream_stream_rpc_method_handler(self.control)
        self.server.add_generic_rpc_handlers((grpc.method_handlers_generic_handler(vector_body.SERVICE.strip("/"), handlers),))
        self.port = self.server.add_insecure_port("127.0.0.1:0")
        self.server.start()

    def channel(self, *_):
        return grpc.insecure_channel(f"127.0.0.1:{self.port}"), ()

    def events(self, request, context):
        while context.is_active():
            if self.called.is_set():
                self.called.clear()
                yield pack((2, pack((3, pack((1, b"\x08\x01"))))))
            status = self.status | (vector_body.ON_CHARGER if self.on_charger else 0)
            yield pack((2, pack((10, pack((15, status), (17, pack((2, int(self.touched)))))))))
            time.sleep(0.02)

    def control(self, requests, context):
        for request in requests:
            if 2 in vector_body.unpack(request):
                self.held += 1
                yield pack((1, b""))
            else:
                self.held -= 1
                return

    def off(self, request, context):
        self.asked.append("off")
        self.on_charger = False
        return DONE

    def turn(self, request, context):
        self.asked.append("turn")
        return pack((2, b""))

    def stop(self, request, context):
        self.stopped.set()
        return b""

    def on(self, request, context):
        self.asked.append("home")
        self.stopped.clear()
        seconds = self.searches.pop(0) if self.searches else None
        if not self.stopped.wait(30 if seconds is None else seconds) and seconds is not None:
            self.on_charger = True
        return DONE


def until(what, seconds=10):
    end = time.monotonic() + seconds
    while not what() and time.monotonic() < end:
        time.sleep(0.02)
    return what()


class Home(unittest.TestCase):
    def setUp(self):
        self.vector, self.said, self.log, self.free = Vector(), [], [], True
        self.addCleanup(self.vector.server.stop, 0)
        patch = mock.patch.object(vector_body, "open_channel", self.vector.channel)
        patch.start()
        self.addCleanup(patch.stop)
        self.he = vector_skills.Access("", "", lambda text, *_, **more: self.said.append((text, more)),
                                       lambda seconds, at_night=False: self.free and (at_night or not self.night), None, self.log.append)
        self.night = False
        self.addCleanup(self.he.stay_out)
        self.vector.on_charger = False

    def over(self):
        return any(line.startswith("home: back") or line.startswith("home: someone") or "could not" in line for line in self.log)

    def test_he_goes_back(self):
        for case in "by day", "at night", "low":
            self.vector.on_charger, self.night, self.vector.low, self.vector.searches = False, case == "at night", case == "low", [0.1]
            self.log.clear()
            self.he.bring_home()
            self.assertTrue(until(self.over), case)
            self.assertTrue(self.vector.on_charger, case)
        self.assertEqual(self.said, [])
        self.assertTrue(until(lambda: self.vector.held == 0))  # and he is his own again

    def test_not_while_he_is_needed(self):
        self.free = False
        self.he.bring_home()
        time.sleep(0.8)
        self.assertEqual(self.vector.asked, [])
        self.free = True
        self.assertTrue(until(lambda: self.vector.on_charger))

    def test_he_goes_on_after_a_call(self):
        self.vector.searches = [None, 0.1]
        self.he.bring_home()
        self.assertTrue(until(lambda: self.vector.asked))
        self.vector.called.set()
        self.assertTrue(until(lambda: self.vector.on_charger))
        self.assertEqual((self.vector.asked, self.said), (["home", "home"], []))

    def test_he_says_so_if_he_cannot(self):
        self.vector.searches = []
        with mock.patch.object(vector_skills, "HOME_SECONDS", 6):
            self.he.bring_home()
            self.assertTrue(until(self.over, 15))
        self.assertTrue(self.vector.stopped.is_set())
        self.assertEqual([text for text, _ in self.said], [vector_skills.LOST])
        self.assertTrue(self.said[0][1]["at_night"])

    def test_someone_is_with_him(self):
        for change in {"touched": True}, {"status": vector_body.PICKED_UP}:
            self.vector.searches, self.vector.asked, self.vector.on_charger = [], [], False
            self.log.clear()
            self.said.clear()
            self.he.bring_home()
            self.assertTrue(until(lambda: self.vector.asked))
            for name, value in change.items():
                setattr(self.vector, name, value)
            self.assertTrue(until(self.over))
            time.sleep(0.3)
            self.assertEqual(self.vector.asked, ["home"])
            self.assertNotIn(vector_skills.LOST, [text for text, _ in self.said])
            self.vector.touched, self.vector.status = False, 0

    def test_stand_down(self):
        self.free = False
        self.he.bring_home()
        self.he.stand_down()
        self.free = True
        time.sleep(0.8)
        self.assertEqual((self.vector.asked, self.said), ([], []))

    def test_an_edge_under_him_is_left_to_his_own_reflex(self):
        """His charger can look like an edge, and he was stopped just before he was on it."""
        self.vector.searches = [0.7]
        self.he.bring_home()
        self.assertTrue(until(lambda: self.vector.asked))
        self.vector.status = vector_body.CLIFF
        self.assertTrue(until(lambda: self.vector.on_charger))
        self.assertEqual(self.vector.asked, ["home"])

    def test_a_question(self):
        """From the question to the charger, through the connector itself."""
        def insist(model, system, content, question, token):
            self.told = system
            if tools:
                self.answers = [question.run(name, arguments)[0][0]["text"] for name, arguments in tools]
            yield "Behold."

        server = bridge.Server(("127.0.0.1", 0), bridge.Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        turn, home = ("turn", {"degrees": 90}), ("go_to_charger", {})
        for returns, on_charger, tools, asked in ((True, True, [turn], ["off", "turn", "home"]), (True, True, [turn, home], ["off", "turn", "home"]),
                                                  (False, True, [turn], ["off", "turn"]), (True, False, [turn], ["turn"]),
                                                  (True, True, [("status", {})], []), (True, True, [], [])):
            self.vector.on_charger, self.vector.asked, self.vector.searches = on_charger, [], [0.1]
            with mock.patch.multiple(bridge, insist=insist, may_move=lambda *_: True, BODY="on", RETURN=returns, ACCESS=self.he,
                                     PORT=server.server_port, SPEAKER=None), mock.patch.object(bridge.Handler, "log_message", lambda *_: None):
                connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=20)
                connection.request("POST", "/v1/chat/completions", json.dumps({"stream": True, "messages": [
                    {"role": "system", "content": "s"}, {"role": "user", "content": "turn left"}]}), {"Authorization": "Bearer " + "k" * 32})
                self.assertIn(b"Behold", connection.getresponse().read())
                connection.close()
                until(lambda: self.vector.asked == asked)
                time.sleep(0.5)
            self.assertEqual(self.vector.asked, asked)
            self.assertEqual(vector_body.COMES_BACK in self.told, returns)


if __name__ == "__main__":
    unittest.main()
