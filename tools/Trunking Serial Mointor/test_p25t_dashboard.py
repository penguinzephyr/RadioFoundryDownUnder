# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors
"""Radio-free tests for the P25T dashboard bridge."""
import json
import sys
import threading
import unittest
from pathlib import Path
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import p25t_dashboard_server as dashboard
import rfoundry_debug as debuglink


def make_views(state=2, blocks=10, failed=1, rssi=-80):
    values = {key: 0 for key in dashboard.P25_KEYS}
    values.update(state=state, on=1, cc=0, cc_hz=851033125, voice_hz=0,
                  rfss=1, site=2, wacn=0xABCDE, sysid=0x2A5, nac=0x293,
                  blocks=blocks, crc_fail=failed, crc_taken=failed)
    p25 = {"p25t." + key: str(value) for key, value in values.items()}
    return p25, {"rssi_dbm": str(rssi)}


class NormalizationTests(unittest.TestCase):
    def test_decimal_hex_rssi_and_crc_health(self):
        p25, core = make_views(blocks=8, failed=2, rssi=-91)
        p25["p25t.wacn"] = "0xABCDE"
        state = dashboard.normalize_views(p25, core)
        self.assertEqual(state["state"], 2)
        self.assertEqual(state["wacn"], 0xABCDE)
        self.assertEqual(state["rssi_dbm"], -91)
        self.assertEqual(state["crc_health"], 75.0)

    def test_bad_or_missing_values_stay_missing(self):
        p25, core = make_views()
        p25["p25t.blocks"] = "invalid"
        p25["p25t.crc_fail"] = "invalid"
        state = dashboard.normalize_views(p25, core)
        self.assertIsNone(state["blocks"])
        self.assertIsNone(state["crc_fail"])
        self.assertIsNone(state["crc_health"])
        self.assertIsNone(dashboard.normalize_views({}, {})["rssi_dbm"])


class ModelTests(unittest.TestCase):
    def test_history_and_events_are_bounded_and_latest_first(self):
        model = dashboard.DashboardModel(history_limit=2, event_limit=2)
        p25, core = make_views(state=2, blocks=10)
        model.update(p25, core, now=1.0)
        p25, core = make_views(state=3, blocks=11, failed=2)
        model.update(p25, core, now=2.0)
        p25, core = make_views(state=3, blocks=12, failed=2)
        model.update(p25, core, now=3.0)
        snapshot = model.snapshot()
        self.assertEqual(snapshot["mode"], "live")
        self.assertEqual(len(snapshot["history"]), 2)
        self.assertEqual([item["t"] for item in snapshot["history"]], [2.0, 3.0])
        self.assertEqual(len(snapshot["events"]), 2)
        self.assertIn("Counters:", snapshot["events"][0]["message"])
        self.assertEqual(snapshot["events"][0]["t"], 3.0)

    def test_disconnect_clears_radio_values_and_keeps_error(self):
        model = dashboard.DashboardModel()
        p25, core = make_views()
        model.update(p25, core, now=1.0)
        model.disconnect("link lost")
        snapshot = model.snapshot()
        self.assertEqual(snapshot["mode"], "disconnected")
        self.assertEqual(snapshot["last_error"], "link lost")
        self.assertIsNone(snapshot["state"]["blocks"])
        self.assertIsNone(snapshot["updated"])
        self.assertIn("Disconnected: link lost", snapshot["events"][0]["message"])

    def test_demo_mode_is_explicit(self):
        model = dashboard.DashboardModel()
        p25, core = dashboard.demo_views(1)
        model.update(p25, core, demo=True, now=1.0)
        snapshot = model.snapshot()
        self.assertEqual(snapshot["mode"], "demo")
        self.assertTrue(snapshot["demo"])
        self.assertIn("not radio data", snapshot["events"][0]["message"])


class FakeLink:
    def __init__(self, fail=False):
        self.fail = fail
        self.prefixes = []
        self.closed = False

    def view_prefix(self, section, prefix=""):
        self.prefixes.append((section, prefix))
        if self.fail:
            raise OSError("link lost")
        p25, core = make_views()
        values = p25 if section == "p25_trunk" else core
        return {key: value for key, value in values.items() if key.startswith(prefix)}

    def version(self):
        return {"version": "test"}

    def close(self):
        self.closed = True


class PagedFakeLink(FakeLink):
    view_prefix = debuglink.DebugLink.view_prefix

    def __init__(self, page_size=32):
        super().__init__()
        self.page_size = page_size
        self.requests = []

    def request(self, cmd, payload):
        self.requests.append(payload)
        section = debuglink.VIEW_SECTIONS[payload[0]]
        offset = int.from_bytes(payload[1:3], "little")
        prefix = payload[5:].decode("ascii")
        p25, core = make_views(state=3, blocks=10, failed=1, rssi=-80)
        p25["p25t.skips"] = "7"
        values = p25 if section == "p25_trunk" else core
        lines = ["%s=%s\n" % (key, value) for key, value in values.items() if key.startswith(prefix)]
        matching = "".join(lines).encode("ascii")
        page = bytearray()
        next_offset = offset
        for line in matching[offset:].splitlines(keepends=True):
            if page and len(page) + len(line) > self.page_size:
                break
            page += line
            next_offset += len(line)
            if len(page) >= self.page_size:
                break
        text = ("section=%s\n" % section).encode("ascii") + bytes(page)
        if next_offset < len(matching):
            text += ("more=%d\n" % next_offset).encode("ascii")
        else:
            text += b"truncated=1\n"
        return 0, bytes(5) + text


class PollerTests(unittest.TestCase):
    def test_live_poller_only_reads_requested_prefixes(self):
        model = dashboard.DashboardModel()
        link = FakeLink()
        poller = dashboard.LivePoller(model, link_factory=lambda: link)
        self.assertTrue(poller.poll_once())
        self.assertEqual(link.prefixes, [("p25_trunk", "p25t."), ("core", "rssi")])
        self.assertEqual(model.snapshot()["version"], {"version": "test"})
        self.assertEqual(model.snapshot()["mode"], "live")

    def test_live_poller_reassembles_paged_truncated_views(self):
        model = dashboard.DashboardModel()
        link = PagedFakeLink(page_size=32)
        poller = dashboard.LivePoller(model, link_factory=lambda: link)
        self.assertTrue(poller.poll_once())
        state = model.snapshot()["state"]
        self.assertEqual(state["state"], 3)
        self.assertEqual(state["blocks"], 10)
        self.assertEqual(state["crc_fail"], 1)
        self.assertEqual(state["skips"], 7)
        self.assertEqual(state["rssi_dbm"], -80)
        self.assertGreater(len(link.requests), 2)

    def test_link_error_leaves_disconnected_snapshot(self):
        model = dashboard.DashboardModel()
        poller = dashboard.LivePoller(model, link_factory=lambda: FakeLink(fail=True))
        self.assertFalse(poller.poll_once())
        self.assertEqual(model.snapshot()["mode"], "disconnected")
        self.assertIn("link lost", model.snapshot()["last_error"])


class EndpointTests(unittest.TestCase):
    def test_demo_state_and_html_endpoints(self):
        model = dashboard.DashboardModel()
        p25, core = dashboard.demo_views(1)
        model.update(p25, core, demo=True, now=1.0)
        server = dashboard.DashboardServer(("127.0.0.1", 0), model)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = "http://127.0.0.1:%d" % server.server_port
        try:
            with urlopen(base + "/api/state", timeout=2) as response:
                payload = json.loads(response.read())
                self.assertEqual(response.status, 200)
            self.assertEqual(payload["mode"], "demo")
            self.assertTrue(payload["demo"])
            self.assertEqual(payload["state"]["blocks"], 100)
            with urlopen(base + "/", timeout=2) as response:
                html = response.read()
                self.assertEqual(response.status, 200)
            self.assertIn(b"P25T Roam Monitor", html)
            self.assertIn(b"DEMO", html)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
