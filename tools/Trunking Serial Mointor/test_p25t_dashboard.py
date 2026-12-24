# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors
"""Radio-free tests for the P25T dashboard bridge."""
import csv
import io
import json
import sys
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from urllib.request import Request, urlopen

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


class RoamScenarioTests(unittest.TestCase):
    def test_predefined_scenarios_have_expected_results(self):
        expected = {
            "weak_fresh": (True, True),
            "stale_weak": (False, False),
            "insufficient_margin": (True, False),
            "voice_active": (False, False),
            "ptt_active": (False, False),
            "unverified_candidate": (False, False),
        }
        for name, (probe, swap) in expected.items():
            with self.subTest(name=name):
                result = dashboard.run_roam_scenario(name)
                self.assertTrue(result["passed"])
                self.assertEqual(result["probe_requested"], probe)
                self.assertEqual(result["swap"], swap)
                self.assertTrue(result["synthetic"])
                self.assertIn("HOST MODEL / SYNTHETIC", result["label"])

    def test_scenario_runners_accept_explicit_thresholds(self):
        runner = dashboard.RoamScenarioRunner()
        result = runner.run("weak_fresh", threshold_dbm=-112, hysteresis_db=8)
        self.assertEqual(result["threshold_dbm"], -112.0)
        self.assertEqual(result["hysteresis_db"], 8.0)
        model = dashboard.DashboardModel()
        result = model.run_scenario(
            "weak_fresh", mode="demo", threshold_dbm=-112, hysteresis_db=8)
        self.assertEqual(result["threshold_dbm"], -112.0)
        self.assertEqual(result["hysteresis_db"], 8.0)

    def test_zero_rssi_does_not_refresh_freshness_or_average(self):
        samples = [
            {"t": 0.0, "rssi_dbm": -110, "state": 2, "candidate_verified": True, "candidate_rssi_dbm": -90},
            {"t": 1.0, "rssi_dbm": 0, "state": 2, "candidate_verified": True, "candidate_rssi_dbm": -90},
            {"t": 2.1, "rssi_dbm": None, "state": 2, "candidate_verified": True, "candidate_rssi_dbm": -90},
        ]
        result = dashboard.evaluate_roam_samples(samples)
        self.assertEqual(result["nonzero_rssi_samples"], 1)
        self.assertEqual(result["anchor_average_dbm"], -110)
        self.assertFalse(result["fresh"])
        self.assertFalse(result["probe_requested"])

    def test_only_control_channel_samples_update_rssi_and_suppress(self):
        samples = [
            {"t": 0.0, "rssi_dbm": -110, "state": 2, "candidate_verified": True, "candidate_rssi_dbm": -90},
            {"t": 0.25, "rssi_dbm": -110, "state": 2, "candidate_verified": True, "candidate_rssi_dbm": -90},
            {"t": 0.5, "rssi_dbm": -50, "state": 3, "candidate_verified": True, "candidate_rssi_dbm": -50},
            {"t": 0.75, "rssi_dbm": -50, "state": 1, "candidate_verified": True, "candidate_rssi_dbm": -50},
            {"t": 1.0, "rssi_dbm": -50, "state": 0, "candidate_verified": True, "candidate_rssi_dbm": -50},
        ]
        result = dashboard.evaluate_roam_samples(samples)
        self.assertEqual(result["nonzero_rssi_samples"], 2)
        self.assertEqual(result["nonzero_candidate_samples"], 2)
        self.assertEqual(result["anchor_average_dbm"], -110)
        self.assertEqual(result["candidate_average_dbm"], -90)
        self.assertEqual(result["last_rssi_t"], 0.25)
        self.assertTrue(result["suppressed"])
        self.assertFalse(result["probe_requested"])

    def test_freshness_gap_restarts_weak_persistence(self):
        samples = [
            {"t": 0.0, "rssi_dbm": -110, "state": 2, "candidate_verified": True, "candidate_rssi_dbm": -90},
            {"t": 0.25, "rssi_dbm": -110, "state": 2, "candidate_verified": True, "candidate_rssi_dbm": -90},
            {"t": 1.0, "rssi_dbm": -110, "state": 2, "candidate_verified": True, "candidate_rssi_dbm": -90},
        ]
        result = dashboard.evaluate_roam_samples(samples)
        self.assertEqual(result["weak_since"], 1.0)
        self.assertEqual(result["weak_duration_s"], 0.0)
        self.assertFalse(result["probe_requested"])

    def test_recovery_hysteresis_and_pending_request_suppression(self):
        samples = [
            {"t": 0.0, "rssi_dbm": -110, "state": 2},
            {"t": 0.25, "rssi_dbm": -90, "state": 2},
            {"t": 0.5, "rssi_dbm": -90, "state": 2},
        ]
        weak = dashboard.evaluate_roam_samples(samples[:2])
        recovered = dashboard.evaluate_roam_samples(samples)
        self.assertTrue(weak["anchor_weak"])
        self.assertFalse(recovered["anchor_weak"])
        pending = dashboard.evaluate_roam_samples([
            {"t": 0.0, "rssi_dbm": -110, "state": 2, "candidate_verified": True, "candidate_rssi_dbm": -90},
            {"t": 0.5, "rssi_dbm": -110, "state": 2, "candidate_verified": True, "candidate_rssi_dbm": -90},
            {"t": 1.0, "rssi_dbm": -110, "state": 2, "voice_request": "WAIT", "candidate_verified": True, "candidate_rssi_dbm": -90},
        ])
        self.assertTrue(pending["suppressed"])
        self.assertFalse(pending["probe_requested"])

    def test_candidate_identity_change_resets_average_and_verification(self):
        samples = [
            {"t": 0.0, "rssi_dbm": -110, "state": 2,
             "candidate_identity": {"nac": 1, "verified": True}, "candidate_rssi_dbm": -90},
            {"t": 0.25, "rssi_dbm": -110, "state": 2,
             "candidate_identity": {"nac": 2}, "candidate_rssi_dbm": -80},
        ]
        changed = dashboard.evaluate_roam_samples(samples)
        self.assertEqual(changed["candidate_average_dbm"], -80)
        self.assertEqual(changed["nonzero_candidate_samples"], 1)
        self.assertFalse(changed["candidate_verified"])
        self.assertFalse(changed["swap"])
        verified = dashboard.evaluate_roam_samples(samples + [
            {"t": 0.5, "rssi_dbm": -110, "state": 2,
             "candidate_identity": {"nac": 2, "verified": True}, "candidate_rssi_dbm": -80},
        ])
        self.assertEqual(verified["candidate_average_dbm"], -80)
        self.assertEqual(verified["nonzero_candidate_samples"], 2)
        self.assertTrue(verified["candidate_verified"])


class RoamCaptureTests(unittest.TestCase):
    def test_capture_is_bounded_and_contains_dashboard_fields(self):
        now = [1.0]
        model = dashboard.DashboardModel(clock=lambda: now[0], roam_capture_limit=3)
        p25, core = make_views()
        model.update(p25, core, now=now[0])
        model.start_capture(now=now[0])
        for index in range(5):
            now[0] = float(index + 2)
            p25, core = make_views(blocks=index, rssi=-80 - index)
            model.update(p25, core, now=now[0])
        bench = model.snapshot()["roam_bench"]
        self.assertEqual(bench["count"], 3)
        self.assertEqual(bench["limit"], 3)
        self.assertTrue(bench["active"])
        sample = bench["samples"][-1]
        for key in ("timestamp", "rssi_dbm", "state", "on", "rfss", "site", "wacn", "sysid", "nac", "cc", "cc_hz", "voice_hz", "tg", "src", "dst", "unit_call", "cc_lost", "hunts", "retunes"):
            self.assertIn(key, sample)
        self.assertEqual(bench["summary"]["min_rssi_dbm"], -84)
        self.assertEqual(bench["summary"]["max_rssi_dbm"], -82)
        model.stop_capture(now=10.0)
        model.update(p25, core, now=11.0)
        self.assertEqual(model.snapshot()["roam_bench"]["count"], 3)
        model.clear_capture()
        self.assertEqual(model.snapshot()["roam_bench"]["count"], 0)
        self.assertFalse(model.snapshot()["roam_bench"]["active"])

    def test_live_and_demo_captures_are_separate(self):
        model = dashboard.DashboardModel(clock=lambda: 1.0)
        p25, core = make_views()
        model.update(p25, core, now=1.0)
        model.start_capture(now=1.0)
        model.update(p25, core, now=2.0)
        p25, core = dashboard.demo_views(1)
        model.update(p25, core, demo=True, now=3.0)
        model.start_capture(mode="demo", now=3.0)
        model.update(p25, core, demo=True, now=4.0)
        self.assertEqual(model.bench_snapshot("live")["count"], 1)
        self.assertEqual(model.bench_snapshot("demo")["count"], 1)
        self.assertNotEqual(model.bench_snapshot("live")["samples"][0]["rssi_dbm"], model.bench_snapshot("demo")["samples"][0]["rssi_dbm"])

    def test_start_capture_requires_a_connected_mode(self):
        model = dashboard.DashboardModel()
        with self.assertRaises(ValueError):
            model.start_capture(now=1.0)
        self.assertFalse(model.bench_snapshot("live")["active"])

    def test_mode_switches_pause_and_resume_captures(self):
        now = [0.0]
        model = dashboard.DashboardModel(clock=lambda: now[0])
        p25, core = make_views()
        model.update(p25, core, now=0.0)
        model.start_capture(now=0.0)
        now[0] = 1.0
        model.update(p25, core, now=1.0)
        now[0] = 2.0
        p25, core = dashboard.demo_views(1)
        model.update(p25, core, demo=True, now=2.0)
        live = model.bench_snapshot("live")
        self.assertFalse(live["active"])
        self.assertTrue(live["paused"])
        self.assertEqual(live["duration"], 2.0)
        model.start_capture(mode="demo", now=2.0)
        now[0] = 3.0
        model.update(p25, core, demo=True, now=3.0)
        now[0] = 5.0
        p25, core = make_views()
        model.update(p25, core, now=5.0)
        demo = model.bench_snapshot("demo")
        self.assertFalse(demo["active"])
        self.assertTrue(demo["paused"])
        self.assertEqual(demo["duration"], 3.0)
        self.assertTrue(model.bench_snapshot("live")["active"])
        now[0] = 6.0
        model.update(p25, core, now=6.0)
        self.assertEqual(model.bench_snapshot("live")["duration"], 3.0)
        now[0] = 8.0
        p25, core = dashboard.demo_views(2)
        model.update(p25, core, demo=True, now=8.0)
        now[0] = 9.0
        model.update(p25, core, demo=True, now=9.0)
        self.assertEqual(model.bench_snapshot("demo")["duration"], 4.0)
        self.assertEqual(model.bench_snapshot("live")["duration"], 5.0)

    def test_csv_has_header_and_captured_values(self):
        model = dashboard.DashboardModel(clock=lambda: 2.0)
        p25, core = make_views()
        model.update(p25, core, now=1.0)
        model.start_capture(now=1.0)
        model.update(p25, core, now=2.0)
        rows = list(csv.DictReader(io.StringIO(model.capture_csv())))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["rssi_dbm"], "-80")
        self.assertEqual(rows[0]["cc_hz"], "851033125")
        self.assertEqual(rows[0]["timestamp"], "2.0")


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

    def test_roam_bench_capture_csv_and_state_endpoints(self):
        model = dashboard.DashboardModel(clock=lambda: 2.0)
        p25, core = make_views()
        model.update(p25, core, now=1.0)
        server = dashboard.DashboardServer(("127.0.0.1", 0), model)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = "http://127.0.0.1:%d" % server.server_port
        try:
            request = Request(base + "/api/roam_bench/start", data=b"{}", method="POST")
            with urlopen(request, timeout=2) as response:
                payload = json.loads(response.read())
                self.assertEqual(response.status, 200)
            self.assertTrue(payload["ok"])
            self.assertTrue(payload["roam_bench"]["active"])
            self.assertTrue(payload["roam_bench"]["capture_active"])

            model.update(p25, core, now=2.0)
            with urlopen(base + "/api/state", timeout=2) as response:
                payload = json.loads(response.read())
            bench = payload["roam_bench"]
            self.assertEqual(bench["mode"], "live")
            self.assertEqual(bench["count"], 1)
            self.assertEqual(bench["samples"][0]["rssi_dbm"], -80)
            self.assertFalse(bench["bridge_required"])
            self.assertTrue(bench["scenarios"])

            with urlopen(base + "/api/roam_bench/capture.csv", timeout=2) as response:
                rows = list(csv.DictReader(io.StringIO(response.read().decode("utf-8"))))
                self.assertEqual(response.status, 200)
                self.assertEqual(response.headers.get_content_type(), "text/csv")
                self.assertEqual(response.headers["Content-Disposition"],
                                 "attachment; filename=p25t-roam-bench.csv")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["cc_hz"], "851033125")

            request = Request(base + "/api/roam_bench/stop", data=b"{}", method="POST")
            with urlopen(request, timeout=2) as response:
                payload = json.loads(response.read())
            self.assertFalse(payload["roam_bench"]["active"])
            self.assertFalse(payload["roam_bench"]["capture_active"])
            self.assertEqual(payload["roam_bench"]["count"], 1)

            request = Request(base + "/api/roam_bench/clear", data=b"{}", method="POST")
            with urlopen(request, timeout=2) as response:
                payload = json.loads(response.read())
            self.assertFalse(payload["roam_bench"]["active"])
            self.assertEqual(payload["roam_bench"]["count"], 0)
            self.assertEqual(payload["roam_bench"]["samples"], [])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_roam_bench_scenario_endpoint(self):
        model = dashboard.DashboardModel()
        p25, core = dashboard.demo_views(1)
        model.update(p25, core, demo=True, now=1.0)
        server = dashboard.DashboardServer(("127.0.0.1", 0), model)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = "http://127.0.0.1:%d" % server.server_port
        try:
            body = json.dumps({
                "scenario": "weak_fresh", "threshold_dbm": -108, "hysteresis_db": 8,
            }).encode("utf-8")
            request = Request(base + "/api/roam_bench/scenario", data=body,
                              headers={"Content-Type": "application/json"}, method="POST")
            with urlopen(request, timeout=2) as response:
                payload = json.loads(response.read())
                self.assertEqual(response.status, 200)
            self.assertTrue(payload["ok"])
            self.assertTrue(payload["passed"])
            self.assertEqual(payload["result"]["scenario"], "weak_fresh")
            self.assertEqual(payload["result"]["threshold_dbm"], -108.0)
            self.assertEqual(payload["result"]["hysteresis_db"], 8.0)
            self.assertTrue(payload["result"]["probe_requested"])
            self.assertTrue(payload["result"]["swap"])
            self.assertTrue(payload["result"]["synthetic"])
            self.assertIn("HOST MODEL / SYNTHETIC", payload["result"]["label"])
            self.assertEqual(payload["roam_bench"]["last_result"]["scenario"], "weak_fresh")
            self.assertEqual(payload["roam_bench"]["mode"], "demo")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_bench_rejects_wrong_methods_and_negative_content_length(self):
        model = dashboard.DashboardModel()
        p25, core = dashboard.demo_views(1)
        model.update(p25, core, demo=True, now=1.0)
        server = dashboard.DashboardServer(("127.0.0.1", 0), model)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def request(method, path, body=b"", headers=None):
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
            connection.request(method, path, body=body, headers=headers or {})
            response = connection.getresponse()
            response.read()
            result = response.status, response.headers.get("Allow")
            connection.close()
            return result

        try:
            self.assertEqual(request("GET", "/api/bench/start"), (405, "POST"))
            self.assertEqual(request("POST", "/api/bench/scenarios"), (405, "GET"))
            status, _ = request(
                "POST", "/api/bench/scenario", headers={"Content-Length": "-1"})
            self.assertEqual(status, 400)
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

    def test_roam_bench_panel_and_bridge_required_notice(self):
        html = dashboard.HTML_PATH.read_text()
        self.assertIn('<section class="panel bench-panel" aria-labelledby="bench-title">', html)
        self.assertIn("<h2 id=\"bench-title\">Roam Bench</h2>", html)
        self.assertIn("HOST MODEL / SYNTHETIC", html)
        self.assertIn('id="bench-bridge-notice" class="meta" hidden', html)
        self.assertIn("Bridge required: open the dashboard through the local HTTP server", html)
        self.assertIn("Direct-file demo mode does not capture radio data.", html)
        for control in ("bench-start", "bench-stop", "bench-clear", "bench-csv", "bench-scenario", "bench-run", "bench-threshold", "bench-hysteresis"):
            self.assertIn('id="' + control + '"', html)
        self.assertIn('for="bench-threshold">Threshold (dBm)</label>', html)
        self.assertIn('for="bench-hysteresis">Hysteresis (dB)</label>', html)
        self.assertIn('id="bench-threshold" name="threshold_dbm" type="number" value="-105"', html)
        self.assertIn('id="bench-hysteresis" name="hysteresis_db" type="number" value="6"', html)
        self.assertIn('threshold_dbm:document.getElementById("bench-threshold").valueAsNumber', html)
        self.assertIn('hysteresis_db:document.getElementById("bench-hysteresis").valueAsNumber', html)
        self.assertIn('href="/api/bench/capture.csv"', html)
        self.assertIn('location.protocol==="file:"', html)
        self.assertIn("bench.bridge_required===true", html)
        self.assertIn('document.getElementById("bench-bridge-notice").hidden=!unavailable', html)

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
