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


def voice_views(tg=201, src=1001, dst=0, unit_call=0, enc=0, voice_hz=855512500):
    p25, core = make_views(state=3)
    p25.update({
        "p25t.tg": str(tg), "p25t.src": str(src), "p25t.dst": str(dst),
        "p25t.unit_call": str(unit_call), "p25t.enc": str(enc),
        "p25t.voice_hz": str(voice_hz),
    })
    return p25, core


class NormalizationTests(unittest.TestCase):
    def test_decimal_hex_rssi_and_crc_health(self):
        p25, core = make_views(blocks=8, failed=2, rssi=-91)
        p25["p25t.wacn"] = "0xABCDE"
        p25["p25t.tg"] = "201"
        p25["p25t.src"] = "1001"
        p25["p25t.dst"] = "0"
        p25["p25t.unit_call"] = "0"
        p25["p25t.enc"] = "1"
        state = dashboard.normalize_views(p25, core)
        self.assertEqual(state["state"], 2)
        self.assertEqual((state["tg"], state["src"], state["dst"], state["unit_call"], state["enc"]),
                         (201, 1001, 0, 0, 1))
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

    def test_traffic_start_poll_end_and_restart(self):
        model = dashboard.DashboardModel()
        p25, core = voice_views()
        model.update(p25, core, now=10.0)
        snapshot = model.snapshot()
        self.assertEqual(snapshot["traffic"]["target"], 201)
        self.assertEqual(snapshot["traffic"]["target_type"], "group")
        self.assertEqual(len(snapshot["traffic_history"]), 1)
        model.update(p25, core, now=11.0)
        snapshot = model.snapshot()
        self.assertEqual(len(snapshot["traffic_history"]), 1)
        self.assertEqual(snapshot["traffic"]["duration"], 1.0)
        p25, core = make_views(state=2)
        model.update(p25, core, now=12.0)
        snapshot = model.snapshot()
        self.assertIsNone(snapshot["traffic"])
        self.assertFalse(snapshot["traffic_history"][0]["active"])
        self.assertEqual(snapshot["traffic_history"][0]["end"], 12.0)
        self.assertEqual(snapshot["traffic_history"][0]["duration"], 2.0)
        p25, core = voice_views(tg=202)
        model.update(p25, core, now=13.0)
        self.assertEqual(len(model.snapshot()["traffic_history"]), 2)
        self.assertEqual(model.snapshot()["traffic_history"][0]["target"], 202)

    def test_unit_target_and_voice_channel_changes(self):
        model = dashboard.DashboardModel()
        p25, core = voice_views(tg=201, dst=0, unit_call=0)
        model.update(p25, core, now=1.0)
        p25, core = voice_views(tg=0, dst=9991234, unit_call=1)
        model.update(p25, core, now=2.0)
        snapshot = model.snapshot()
        self.assertEqual(len(snapshot["traffic_history"]), 2)
        self.assertEqual(snapshot["traffic"]["target_type"], "unit")
        self.assertEqual(snapshot["traffic"]["target"], 9991234)
        model.update(p25, core, now=3.0)
        self.assertEqual(len(model.snapshot()["traffic_history"]), 2)
        p25, core = voice_views(tg=0, dst=9991234, unit_call=1, voice_hz=855525000)
        model.update(p25, core, now=4.0)
        self.assertEqual(len(model.snapshot()["traffic_history"]), 3)

    def test_traffic_history_bound_and_mode_separation(self):
        model = dashboard.DashboardModel(traffic_history_limit=2)
        for index in range(3):
            p25, core = voice_views(tg=200 + index)
            model.update(p25, core, now=index * 2 + 1.0)
            p25, core = make_views(state=2)
            model.update(p25, core, now=index * 2 + 2.0)
        snapshot = model.snapshot()
        self.assertEqual(len(snapshot["traffic_history"]), 2)
        self.assertEqual([item["target"] for item in snapshot["traffic_history"]], [202, 201])
        p25, core = voice_views(tg=300)
        model.update(p25, core, now=10.0)
        p25, core = make_views(state=2)
        model.update(p25, core, now=11.0)
        p25, core = dashboard.demo_views(9)
        model.update(p25, core, demo=True, now=12.0)
        self.assertEqual(len(model.snapshot()["traffic_history"]), 1)
        p25, core = make_views(state=2)
        model.update(p25, core, now=13.0)
        self.assertEqual(len(model.snapshot()["traffic_history"]), 2)
        self.assertTrue(all(item["target"] != 200 for item in model.snapshot()["traffic_history"]))

    def test_disconnect_finalizes_active_call(self):
        model = dashboard.DashboardModel(clock=lambda: 5.0)
        p25, core = voice_views()
        model.update(p25, core, now=1.0)
        model.disconnect("link lost")
        snapshot = model.snapshot()
        self.assertIsNone(snapshot["traffic"])
        self.assertFalse(snapshot["traffic_history"][0]["active"])
        self.assertEqual(snapshot["traffic_history"][0]["end"], 5.0)

    def test_site_history_tracks_only_identity_changes(self):
        model = dashboard.DashboardModel()
        p25, core = make_views()
        model.update(p25, core, now=1.0)
        model.update(p25, core, now=2.0)
        snapshot = model.snapshot()
        self.assertEqual(len(snapshot["site_history"]), 1)
        first = snapshot["site_history"][0]
        self.assertTrue(first["active"])
        self.assertEqual(first["start"], 1.0)
        self.assertEqual(first["duration"], 1.0)
        self.assertEqual((first["rfss"], first["site"], first["cc_hz"]), (1, 2, 851033125))
        self.assertEqual(first["rssi_dbm"], -80)

        p25["p25t.site"] = "3"
        p25["p25t.cc_hz"] = "851045625"
        model.update(p25, core, now=3.0)
        snapshot = model.snapshot()
        self.assertEqual(len(snapshot["site_history"]), 2)
        self.assertEqual(snapshot["site_history"][0]["site"], 3)
        self.assertTrue(snapshot["site_history"][0]["active"])
        self.assertFalse(snapshot["site_history"][1]["active"])
        self.assertEqual(snapshot["site_history"][1]["end"], 3.0)
        self.assertEqual(snapshot["site_history"][1]["duration"], 2.0)
        self.assertIn("Site change:", snapshot["events"][0]["message"])
        model.update(p25, core, now=4.0)
        self.assertEqual(len(model.snapshot()["site_history"]), 2)

    def test_site_history_retains_identity_through_unknown_samples(self):
        model = dashboard.DashboardModel()
        p25, core = make_views()
        model.update(p25, core, now=1.0)

        p25, core = make_views()
        del p25["p25t.site"]
        model.update(p25, core, now=2.0)
        p25["p25t.site"] = "255"
        model.update(p25, core, now=3.0)
        for key, value in {
            "rfss": "255", "site": "255", "wacn": "0xFFFFFF",
            "sysid": "0xFFFF", "nac": "0xFFF", "cc": "255", "cc_hz": "0",
        }.items():
            p25["p25t." + key] = value
        model.update(p25, core, now=4.0)

        snapshot = model.snapshot()
        self.assertEqual(len(snapshot["site_history"]), 1)
        self.assertTrue(snapshot["site_history"][0]["active"])
        self.assertEqual(snapshot["site_history"][0]["site"], 2)
        self.assertFalse(any("Site change:" in event["message"] for event in snapshot["events"]))

        p25, core = make_views()
        p25["p25t.site"] = "3"
        model.update(p25, core, now=5.0)
        snapshot = model.snapshot()
        self.assertEqual(len(snapshot["site_history"]), 2)
        self.assertEqual(snapshot["site_history"][0]["site"], 3)
        self.assertTrue(snapshot["site_history"][0]["active"])
        self.assertEqual(snapshot["site_history"][1]["site"], 2)
        self.assertFalse(snapshot["site_history"][1]["active"])
        self.assertEqual(snapshot["site_history"][1]["end"], 5.0)
        site_events = [event for event in snapshot["events"] if "Site change:" in event["message"]]
        self.assertEqual(len(site_events), 1)

    def test_site_history_handles_unknown_and_finalizes_on_disconnect(self):
        model = dashboard.DashboardModel(clock=lambda: 8.0)
        model.update({}, {}, now=1.0)
        self.assertEqual(model.snapshot()["site_history"], [])
        p25, core = make_views()
        for key, value in {
            "rfss": "255", "site": "255", "wacn": "0xFFFFFF",
            "sysid": "0xFFFF", "nac": "0xFFF", "cc": "255", "cc_hz": "0",
        }.items():
            p25["p25t." + key] = value
        model.update(p25, core, now=2.0)
        self.assertEqual(model.snapshot()["site_history"], [])
        p25, core = make_views()
        model.update(p25, core, now=3.0)
        model.disconnect("link lost")
        snapshot = model.snapshot()
        self.assertEqual(len(snapshot["site_history"]), 1)
        self.assertFalse(snapshot["site_history"][0]["active"])
        self.assertEqual(snapshot["site_history"][0]["end"], 8.0)
        self.assertEqual(snapshot["raw_data"], {"p25_trunk": {}, "core": {}})

    def test_site_history_is_bounded_and_separate_by_mode(self):
        model = dashboard.DashboardModel(site_history_limit=2)
        for index, site in enumerate((2, 3, 4), start=1):
            p25, core = make_views()
            p25["p25t.site"] = str(site)
            model.update(p25, core, now=float(index))
        self.assertEqual([item["site"] for item in model.snapshot()["site_history"]], [4, 3])
        p25, core = dashboard.demo_views(1)
        model.update(p25, core, demo=True, now=4.0)
        self.assertEqual(len(model.snapshot()["site_history"]), 1)
        p25, core = dashboard.demo_views(12)
        model.update(p25, core, demo=True, now=5.0)
        self.assertEqual(len(model.snapshot()["site_history"]), 2)
        p25, core = make_views()
        model.update(p25, core, now=6.0)
        self.assertEqual(len(model.snapshot()["site_history"]), 2)
        self.assertEqual(model.snapshot()["site_history"][0]["site"], 2)

    def test_demo_stream_exercises_site_change(self):
        model = dashboard.DashboardModel()
        for tick in range(1, 13):
            p25, core = dashboard.demo_views(tick)
            model.update(p25, core, demo=True, now=float(tick))
        snapshot = model.snapshot()
        self.assertEqual(len(snapshot["site_history"]), 2)
        self.assertEqual(snapshot["site_history"][0]["site"], 5)
        self.assertEqual(snapshot["site_history"][1]["site"], 4)
        self.assertFalse(snapshot["site_history"][1]["active"])
        self.assertTrue(any("Site change:" in event["message"] for event in snapshot["events"]))

    def test_raw_views_are_preserved_without_changing_normalized_state(self):
        model = dashboard.DashboardModel()
        p25, core = make_views()
        p25["p25t.extra"] = "<raw>"
        core["core_extra"] = "value"
        model.update(p25, core, now=1.0)
        snapshot = model.snapshot()
        self.assertEqual(snapshot["raw_data"]["p25_trunk"], p25)
        self.assertEqual(snapshot["raw_data"]["core"], core)
        self.assertNotIn("extra", snapshot["state"])
        p25["p25t.site"] = "99"
        self.assertEqual(snapshot["raw_data"]["p25_trunk"]["p25t.site"], "2")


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
        p25, core = dashboard.demo_views(9)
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
            self.assertEqual(payload["state"]["blocks"], 104)
            self.assertIn("traffic", payload)
            self.assertIn("traffic_history", payload)
            self.assertIsNotNone(payload["traffic"])
            self.assertEqual(len(payload["traffic_history"]), 1)
            with urlopen(base + "/", timeout=2) as response:
                html = response.read()
                self.assertEqual(response.status, 200)
            self.assertIn(b"P25T Roam Monitor", html)
            self.assertIn(b"DEMO", html)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


class HtmlTests(unittest.TestCase):
    def test_accessible_help_and_closed_raw_panel(self):
        html = dashboard.HTML_PATH.read_text()
        self.assertIn("<details class=\"panel raw-panel\"", html)
        self.assertNotIn("<details class=\"panel raw-panel\" open", html)
        self.assertIn("Raw debug-link data", html)
        self.assertIn("data-help=", html)
        self.assertIn("tabindex=\"0\"", html)
        self.assertIn("addEventListener(\"focus\"", html)
        for field in ("retunes", "hunts", "fallback", "wrong_sys", "cc_lost", "untuned", "skips", "crc_fail", "crc_taken", "rssi_dbm", "state"):
            self.assertIn('data-field="' + field + '"', html)
        self.assertIn("textContent=value", html)
        self.assertIn("siteHistory", html)
        self.assertIn("site:tick<12?4:5", html)

    def test_endpoint_exposes_raw_and_site_history(self):
        model = dashboard.DashboardModel()
        p25, core = dashboard.demo_views(12)
        model.update(p25, core, demo=True, now=1.0)
        server = dashboard.DashboardServer(("127.0.0.1", 0), model)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urlopen("http://127.0.0.1:%d/api/state" % server.server_port, timeout=2) as response:
                payload = json.loads(response.read())
            self.assertEqual(payload["raw_data"]["p25_trunk"], p25)
            self.assertEqual(payload["raw_data"]["core"], core)
            self.assertEqual(len(payload["site_history"]), 1)
            self.assertEqual(payload["site_history"][0]["site"], 5)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
