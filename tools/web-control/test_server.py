# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors
# Copyright (c) 2027 Rodney Grech
"""Exercise the localhost API with a fake link; never opens a radio port."""
import base64
import json
import tempfile
from pathlib import Path
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
import server
from cps_fast import OP_BEGIN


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

    def view_prefix(self, section, prefix, limit):
        assert section == "features" and prefix == "battery"
        self.battery_reads = getattr(self, "battery_reads", 0) + 1
        return {"battery": "normal", "battery_pct": "76", "battery_mv": "7820"}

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
        server.LISTEN_OWNER = None

    def call(self, path, body=None, token=True, listener=None):
        headers = {"Content-Type": "application/json"}
        if listener is not None:
            headers["X-Listener-ID"] = listener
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

    def test_local_tool_assets_allow_cache_query(self):
        previous = server.TOOLS_ROOT
        with tempfile.TemporaryDirectory() as folder:
            server.TOOLS_ROOT = Path(folder).resolve()
            (Path(folder) / "test.js").write_text("export const value = 1;", encoding="utf-8")
            try:
                with urllib.request.urlopen(self.base + "/workbench/test.js?v=abc") as response:
                    self.assertEqual(response.headers["Content-Type"], "text/javascript")
                    self.assertEqual(response.headers["X-Frame-Options"], "SAMEORIGIN")
                    self.assertIn(b"export const", response.read())
                with self.assertRaises(urllib.error.HTTPError):
                    urllib.request.urlopen(self.base + "/workbench/%2e%2e/server.py")
            finally:
                server.TOOLS_ROOT = previous

    def test_embedded_tools_only_hide_site_chrome_and_practice_links(self):
        previous = server.TOOLS_ROOT
        with tempfile.TemporaryDirectory() as folder:
            server.TOOLS_ROOT = Path(folder).resolve()
            html = b'<html><head></head><body><div id="flasher">Choose a Task</div></body></html>'
            (server.TOOLS_ROOT / "index.html").write_bytes(html)
            try:
                with urllib.request.urlopen(self.base + "/workbench/index.html?embedded=1") as response:
                    embedded = response.read()
                    self.assertIn(b"console-embedded-tools", embedded)
                    self.assertIn(b"#sim", embedded)
                    self.assertIn(b"Choose a Task", embedded)
                with urllib.request.urlopen(self.base + "/workbench/index.html") as response:
                    self.assertEqual(response.read(), html)
            finally:
                server.TOOLS_ROOT = previous

    def test_battery_is_real_and_cached_between_status_polls(self):
        first = self.call("/api/status")
        self.assertEqual(first["battery"], {"percent": 76, "millivolts": 7820})
        self.call("/api/status")
        self.assertEqual(self.link.battery_reads, 1)

    def test_battery_unavailable_does_not_break_core_status(self):
        self.link.view_prefix = lambda *args, **kw: {"battery": "none", "battery_pct": "0"}
        status = self.call("/api/status")
        self.assertIsNone(status["battery"])
        self.assertEqual(status["channel_name"], "Test")

    def test_zero_percent_battery_is_displayable(self):
        self.link.view_prefix = lambda *args, **kw: {"battery": "low", "battery_pct": "0"}
        self.assertEqual(self.call("/api/status")["battery"]["percent"], 0)

    def test_alpha_tag_prefers_radio_contact_and_falls_back_to_number(self):
        status = {"mode": "p25", "p25_trunk": {"p25t.tg": "20005"}}
        known = server.digital_label(status, {"groups": {"20005": "Operations"}, "units": {}})
        self.assertEqual(known["name"], "Operations")
        unknown = server.digital_label(status, {"groups": {}, "units": {}})
        self.assertEqual(unknown["id"], 20005)
        self.assertEqual(unknown["name"], "")
        self.assertIsNone(server.digital_label({"mode": "fm"}, {"groups": {}, "units": {}}))

    def test_dmr_uses_the_radios_received_destination_name(self):
        status = {"mode": "dmr", "dmr_call": {"call.dst": "91", "call.group": "1", "call.dst_name": "Worldwide"}}
        self.assertEqual(server.digital_label(status, {"groups": {}, "units": {}})["name"], "Worldwide")

    def test_contact_reader_refuses_write_operations(self):
        with self.assertRaises(ValueError):
            server.ContactReader(self.link).request(OP_BEGIN)

    def test_pwa_uses_the_roo_icon(self):
        with urllib.request.urlopen(self.base + "/manifest.webmanifest?v=roo-1") as response:
            manifest = json.load(response)
            self.assertEqual(response.headers["Content-Type"], "application/manifest+json")
            self.assertEqual(manifest["icons"][0]["src"], "/icon.svg?v=roo-1")
        with urllib.request.urlopen(self.base + "/icon.svg?v=roo-1") as response:
            self.assertEqual(response.headers["Content-Type"], "image/svg+xml")
            self.assertIn(b"downunder-badge", response.read())

    def test_only_one_tab_can_consume_voice(self):
        self.call("/api/listen", {"on": True}, listener="first")
        with self.assertRaises(urllib.error.HTTPError):
            self.call("/api/listen", {"on": True}, listener="second")
        with self.assertRaises(urllib.error.HTTPError):
            self.call("/api/voice", listener="second")
        self.call("/api/listen", {"on": False}, listener="second")
        self.assertTrue(server.LISTENING)
        self.call("/api/voice", listener="first")
        self.call("/api/listen", {"on": False}, listener="first")
        self.assertFalse(server.LISTENING)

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
        self.call("/api/listen", {"on": True})
        self.link.fail_stop = True
        with self.assertRaises(urllib.error.HTTPError):
            self.call("/api/listen", {"on": False})
        self.assertFalse(server.LISTENING)

    def test_disconnect_after_unplug(self):
        self.call("/api/listen", {"on": True})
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
