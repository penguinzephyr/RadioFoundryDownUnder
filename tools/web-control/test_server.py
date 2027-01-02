# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors
# Copyright (c) 2027 Rodney Grech
"""Exercise the localhost API with a fake link; never opens a radio port."""
import base64
import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
import server


class FakeLink:
    def __init__(self):
        self.s = self
        self.closed = 0
        self.fail_stop = False
        self.features = "VOICE_STREAM"
        self.requests = 0

    def view_section(self, section):
        if section == "core":
            return 0, 0, {"mode": "p25", "channel_name": "Test"}
        return 0, 0, {"p25t.on": "1", "p25t.state": "3", "p25t.wacn": "781824",
                       "p25t.sysid": "721", "p25t.rfss": "1", "p25t.site": "2",
                       "p25t.tg": "123", "p25t.src": "456"}

    def version(self):
        return {"features": self.features}

    def close(self):
        self.closed += 1

    def request(self, command, payload):
        self.requests += 1
        assert command == server.AIR
        if payload[0] == server.AIR_OP_VOICE_STOP and self.fail_stop:
            raise OSError("Simulated unplug")
        return 0, b"\0\0\0\0\0"


class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.http = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.base = "http://127.0.0.1:%d" % cls.http.server_port
        cls.thread = threading.Thread(target=cls.http.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        cls.http.server_close()
        cls.thread.join()

    def setUp(self):
        self.link = FakeLink()
        server.LINK = self.link
        server.LISTENING = False

    def call(self, path, body=None, token=True):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["X-Control-Token"] = server.TOKEN
        request = urllib.request.Request(self.base + path, headers=headers,
                                         data=None if body is None else json.dumps(body).encode())
        with urllib.request.urlopen(request, timeout=3) as response:
            return json.load(response)

    def test_trunk_status_preserves_call_ids(self):
        data = self.call("/api/status")
        self.assertEqual(data["channel_name"], "Test")
        self.assertEqual(data["p25_trunk"]["p25t.tg"], "123")
        self.assertEqual(data["p25_trunk"]["p25t.src"], "456")

    def test_trunk_failure_keeps_core_status(self):
        original = self.link.view_section
        def view(section):
            if section == "p25_trunk":
                raise OSError("Unavailable")
            return original(section)
        self.link.view_section = view
        data = self.call("/api/status")
        self.assertEqual(data["channel_name"], "Test")
        self.assertEqual(data["p25_trunk_error"], "Unavailable")

    def test_no_token(self):
        with self.assertRaises(urllib.error.HTTPError) as raised:
            self.call("/api/listen", {"on": True}, token=False)
        self.assertEqual(raised.exception.code, 403)
        self.assertFalse(server.LISTENING)

    def test_listen_and_records(self):
        self.call("/api/listen", {"on": True})
        self.assertTrue(server.LISTENING)
        data = self.call("/api/voice")
        self.assertEqual(base64.b64decode(data["packet"]), bytes(5))
        self.call("/api/listen", {"on": False})
        self.assertFalse(server.LISTENING)

    def test_stop_after_unplug(self):
        server.LISTENING = True
        self.link.fail_stop = True
        with self.assertRaises(urllib.error.HTTPError):
            self.call("/api/listen", {"on": False})
        self.assertFalse(server.LISTENING)

    def test_disconnect_after_unplug(self):
        server.LISTENING = True
        self.link.fail_stop = True
        with self.assertRaises(urllib.error.HTTPError):
            self.call("/api/disconnect", {})
        self.assertIsNone(server.LINK)
        self.assertFalse(server.LISTENING)
        self.assertGreaterEqual(self.link.closed, 1)

    def test_transmit_key_rejected(self):
        with self.assertRaises(urllib.error.HTTPError) as raised:
            self.call("/api/key", {"key": "ptt"})
        self.assertEqual(raised.exception.code, 400)

    def test_strict_boolean(self):
        with self.assertRaises(urllib.error.HTTPError):
            self.call("/api/listen", {"on": "false"})
        self.assertFalse(server.LISTENING)

    def test_missing_capability_sends_no_stream_command(self):
        self.link.features = "P25,DEBUGLINK"
        with self.assertRaises(urllib.error.HTTPError):
            self.call("/api/listen", {"on": True})
        self.assertEqual(self.link.requests, 0)


if __name__ == "__main__":
    unittest.main()
