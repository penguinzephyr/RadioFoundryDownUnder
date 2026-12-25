#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors
"""Read-only P25T monitor bridge and labelled synthetic demo."""
import argparse
import csv
import io
import json
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

HTML_PATH = Path(__file__).with_name("p25t_dashboard.html")
P25_KEYS = (
    "state", "on", "cc", "cc_hz", "voice_hz", "rfss", "site", "wacn", "sysid", "nac",
    "blocks", "crc_fail", "crc_taken", "cc_lost", "hunts", "fallback", "wrong_sys",
    "retunes", "untuned", "skips", "tg", "src", "dst", "unit_call", "enc",
)
COUNTER_KEYS = (
    "blocks", "crc_fail", "crc_taken", "cc_lost", "hunts", "fallback", "wrong_sys",
    "retunes", "untuned", "skips",
)
STATE_NAMES = {0: "Off", 1: "Hunting", 2: "Control channel", 3: "Voice channel"}
HISTORY_KEYS = ("rssi_dbm", "blocks", "crc_fail", "crc_taken", "crc_health")
SITE_KEYS = ("rfss", "site", "wacn", "sysid", "nac", "cc", "cc_hz")
SITE_UNKNOWN = {
    "rfss": {0xFF}, "site": {0xFF}, "wacn": {0xFFFFFF, 0xFFFFFFFF},
    "sysid": {0xFFFF}, "nac": {0xFFF}, "cc": {0xFF}, "cc_hz": {0},
}


def as_int(value):
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    try:
        return int(str(value).strip(), 0)
    except (TypeError, ValueError):
        return None


def empty_state():
    state = {key: None for key in P25_KEYS}
    state.update(rssi_dbm=None, crc_health=None)
    return state


def normalize_views(p25, core):
    state = {key: as_int(p25.get("p25t." + key)) for key in P25_KEYS}
    state["rssi_dbm"] = as_int(core.get("rssi_dbm"))
    state["crc_health"] = None
    blocks, failed = state["blocks"], state["crc_fail"]
    if blocks is not None and failed is not None and blocks > 0 and 0 <= failed <= blocks:
        state["crc_health"] = round(100.0 * (blocks - failed) / blocks, 3)
    return state


def history_sample(state, now):
    sample = {key: state.get(key) for key in HISTORY_KEYS}
    sample.update(t=now, state=state.get("state"))
    return sample


def site_identity(state, previous=None):
    identity = {}
    for key in SITE_KEYS:
        value = state.get(key)
        if value is None or value in SITE_UNKNOWN[key]:
            value = previous.get(key) if previous is not None else None
        identity[key] = value
    return identity


def site_known(identity):
    return any(value is not None for value in identity.values())


def site_label(identity):
    parts = []
    if identity.get("rfss") is not None or identity.get("site") is not None:
        parts.append("RFSS %s/site %s" % (identity.get("rfss"), identity.get("site")))
    if any(identity.get(key) is not None for key in ("wacn", "sysid", "nac")):
        parts.append("WACN %s/sysid %s/NAC %s" % (
            identity.get("wacn"), identity.get("sysid"), identity.get("nac")))
    if identity.get("cc") is not None or identity.get("cc_hz") is not None:
        parts.append("CC %s/%s Hz" % (identity.get("cc"), identity.get("cc_hz")))
    return ", ".join(parts) if parts else "unknown"


def new_site_segment(identity, state, now):
    segment = {key: identity.get(key) for key in SITE_KEYS}
    segment.update(
        start=now,
        end=None,
        duration=0.0,
        active=True,
        rssi_dbm=state.get("rssi_dbm"),
    )
    return segment


def new_traffic_call(state, now):
    unit_call = state.get("unit_call")
    if unit_call == 0:
        target_type, target = "group", state.get("tg")
    elif unit_call == 1:
        target_type, target = "unit", state.get("dst")
    else:
        target_type, target = "unknown", None
    return {
        "start": now,
        "end": None,
        "duration": 0.0,
        "active": True,
        "target_type": target_type,
        "target": target,
        "tg": state.get("tg"),
        "src": state.get("src"),
        "dst": state.get("dst"),
        "unit_call": unit_call,
        "voice_hz": state.get("voice_hz"),
        "rfss": state.get("rfss"),
        "site": state.get("site"),
        "enc": state.get("enc"),
    }


def update_traffic_call(call, state, now):
    unit_call = state.get("unit_call")
    if unit_call == 0:
        target_type, target = "group", state.get("tg")
    elif unit_call == 1:
        target_type, target = "unit", state.get("dst")
    else:
        target_type, target = "unknown", None
    call.update(
        target_type=target_type,
        target=target,
        tg=state.get("tg"),
        src=state.get("src"),
        dst=state.get("dst"),
        unit_call=unit_call,
        voice_hz=state.get("voice_hz"),
        rfss=state.get("rfss"),
        site=state.get("site"),
        enc=state.get("enc"),
        duration=max(0.0, now - call["start"]),
    )


def traffic_identity(call):
    return call["target_type"], call["target"], call["voice_hz"]


ROAM_CAPTURE_LIMIT = 600
ROAM_THRESHOLD_DBM = -105
ROAM_HYSTERESIS_DB = 6
ROAM_WEAK_PERSISTENCE_S = 2.0
ROAM_FRESHNESS_S = 0.5
ROAM_SYNTHETIC_LABEL = "HOST MODEL / SYNTHETIC - not live radio validation"
CAPTURE_FIELDS = ("timestamp",) + P25_KEYS + ("rssi_dbm", "crc_health")


def capture_sample(state, now):
    sample = {"t": now, "timestamp": now}
    sample.update({key: state.get(key) for key in P25_KEYS})
    sample.update(rssi_dbm=state.get("rssi_dbm"), crc_health=state.get("crc_health"))
    return sample


def capture_csv(samples):
    if hasattr(samples, "samples"):
        samples = samples.samples
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=CAPTURE_FIELDS, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    for sample in samples:
        row = {key: sample.get(key) for key in CAPTURE_FIELDS}
        row["timestamp"] = sample.get("timestamp", sample.get("t"))
        writer.writerow(row)
    return output.getvalue()


def _nonzero_number(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number == 0 or number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _boolean(value):
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _roam_sample(t, rssi_dbm, **values):
    sample = {
        "t": t,
        "rssi_dbm": rssi_dbm,
        "state": 2,
        "on": 1,
        "ptt": False,
        "voice_request": "IDLE",
        "candidate_verified": True,
        "candidate_rssi_dbm": -90,
    }
    sample.update(values)
    return sample


ROAM_SCENARIOS = {
    "weak_fresh": {
        "label": "Weak anchor with fresh RSSI",
        "description": "A weak anchor remains weak for two seconds and has a fresh sample; a verified strong candidate is probed.",
        "expected": "Probe requested and candidate swap",
        "expected_probe": True,
        "expected_swap": True,
        "threshold_dbm": ROAM_THRESHOLD_DBM,
        "hysteresis_db": ROAM_HYSTERESIS_DB,
        "samples": [
            _roam_sample(0.0, -110),
            _roam_sample(0.5, -110),
            _roam_sample(1.0, -110),
            _roam_sample(1.5, -110),
            _roam_sample(2.0, -110),
            _roam_sample(2.1, -110),
        ],
    },
    "stale_weak": {
        "label": "Stale weak RSSI",
        "description": "The anchor has been weak for two seconds, but its last nonzero RSSI sample is older than 500 ms.",
        "expected": "No probe",
        "expected_probe": False,
        "expected_swap": False,
        "threshold_dbm": ROAM_THRESHOLD_DBM,
        "hysteresis_db": ROAM_HYSTERESIS_DB,
        "samples": [
            _roam_sample(0.0, -110),
            _roam_sample(1.0, -110),
            _roam_sample(2.0, None),
        ],
    },
    "insufficient_margin": {
        "label": "Insufficient candidate margin",
        "description": "The candidate reaches the threshold but is less than the hysteresis margin above the anchor average.",
        "expected": "Probe may be requested; no candidate swap",
        "expected_probe": None,
        "expected_swap": False,
        "threshold_dbm": ROAM_THRESHOLD_DBM,
        "hysteresis_db": ROAM_HYSTERESIS_DB,
        "samples": [
            _roam_sample(0.0, -110, candidate_rssi_dbm=-105),
            _roam_sample(0.5, -110, candidate_rssi_dbm=-105),
            _roam_sample(1.0, -110, candidate_rssi_dbm=-105),
            _roam_sample(1.5, -110, candidate_rssi_dbm=-105),
            _roam_sample(2.0, -110, candidate_rssi_dbm=-105),
            _roam_sample(2.1, -110, candidate_rssi_dbm=-105),
        ],
    },
    "voice_active": {
        "label": "Voice active",
        "description": "Voice-follower state suppresses an RSSI probe even when the anchor and candidate look eligible.",
        "expected": "No probe",
        "expected_probe": False,
        "expected_swap": False,
        "threshold_dbm": ROAM_THRESHOLD_DBM,
        "hysteresis_db": ROAM_HYSTERESIS_DB,
        "samples": [
            _roam_sample(0.0, -110),
            _roam_sample(1.0, -110),
            _roam_sample(2.1, -110, state=3),
        ],
    },
    "ptt_active": {
        "label": "PTT active",
        "description": "PTT suppresses an RSSI probe even when the anchor and candidate look eligible.",
        "expected": "No probe",
        "expected_probe": False,
        "expected_swap": False,
        "threshold_dbm": ROAM_THRESHOLD_DBM,
        "hysteresis_db": ROAM_HYSTERESIS_DB,
        "samples": [
            _roam_sample(0.0, -110),
            _roam_sample(1.0, -110),
            _roam_sample(2.1, -110, ptt=True),
        ],
    },
    "unverified_candidate": {
        "label": "Unverified candidate identity",
        "description": "A candidate without verified identity cannot trigger a probe or a swap.",
        "expected": "No probe and no swap",
        "expected_probe": False,
        "expected_swap": False,
        "threshold_dbm": ROAM_THRESHOLD_DBM,
        "hysteresis_db": ROAM_HYSTERESIS_DB,
        "samples": [
            _roam_sample(0.0, -110, candidate_verified=False),
            _roam_sample(1.0, -110, candidate_verified=False),
            _roam_sample(2.1, -110, candidate_verified=False),
        ],
    },
}
ROAM_SCENARIOS["voice_ptt"] = ROAM_SCENARIOS["voice_active"]
ROAM_SCENARIO_ALIASES = {
    "weak+fresh": "weak_fresh",
    "weak_fresh_anchor": "weak_fresh",
    "stale_weak_rssi": "stale_weak",
    "insufficient_candidate_margin": "insufficient_margin",
    "voice_or_ptt_active": "voice_ptt",
    "unverified": "unverified_candidate",
}


def scenario_list():
    return [
        {
            "id": name,
            "label": definition["label"],
            "description": definition["description"],
            "expected": definition["expected"],
            "synthetic": True,
        }
        for name, definition in ROAM_SCENARIOS.items()
        if name != "voice_ptt"
    ]


def _canonical_scenario(name):
    key = str(name).strip().lower().replace("-", "_").replace(" ", "_")
    key = ROAM_SCENARIO_ALIASES.get(key, key)
    if key not in ROAM_SCENARIOS:
        raise ValueError("Unknown roam scenario: %s" % name)
    return key


def _candidate_identity_key(identity):
    if isinstance(identity, dict):
        identity = {key: value for key, value in identity.items() if key != "verified"}
    try:
        return json.dumps(identity, sort_keys=True, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        return repr(identity)


def evaluate_roam_samples(samples, threshold_dbm=ROAM_THRESHOLD_DBM,
                          hysteresis_db=ROAM_HYSTERESIS_DB,
                          weak_persistence_s=ROAM_WEAK_PERSISTENCE_S,
                          freshness_s=ROAM_FRESHNESS_S):
    threshold = float(threshold_dbm)
    hysteresis = float(hysteresis_db)
    persistence = float(weak_persistence_s)
    freshness = float(freshness_s)
    recovery = threshold + hysteresis
    anchor_sum = 0.0
    anchor_count = 0
    candidate_sum = 0.0
    candidate_count = 0
    anchor_average = None
    candidate_average = None
    weak_since = None
    last_rssi_t = None
    candidate_verified = False
    candidate_identity_seen = False
    candidate_identity_key = None
    final = {}
    probe_requested = False
    swap = False
    suppressed = False
    suppression_reason = None
    for item in samples:
        sample = dict(item)
        final = sample
        try:
            now = float(sample.get("t", sample.get("timestamp", 0)))
        except (TypeError, ValueError):
            now = 0.0
        state = as_int(sample.get("state", sample.get("follower_state")))
        control = state == 2
        was_weak = weak_since is not None and anchor_average is not None and anchor_average < recovery
        rssi = _nonzero_number(sample.get("rssi_dbm", sample.get("rssi")))
        if control and rssi is not None:
            if last_rssi_t is not None and now - last_rssi_t > freshness:
                weak_since = None
            anchor_sum += rssi
            anchor_count += 1
            anchor_average = anchor_sum / anchor_count
            if anchor_average >= recovery:
                weak_since = None
            elif anchor_average < threshold:
                if weak_since is None:
                    weak_since = now
            elif was_weak and weak_since is None:
                weak_since = now
            last_rssi_t = now
        identity_present = "candidate_identity" in sample
        identity = sample.get("candidate_identity")
        if identity_present:
            identity_key = _candidate_identity_key(identity)
            if not candidate_identity_seen or identity_key != candidate_identity_key:
                candidate_sum = 0.0
                candidate_count = 0
                candidate_average = None
                candidate_verified = False
            candidate_identity_seen = True
            candidate_identity_key = identity_key
        if isinstance(identity, dict) and "verified" in identity:
            candidate_verified = _boolean(identity.get("verified"))
        elif "candidate_verified" in sample:
            candidate_verified = _boolean(sample.get("candidate_verified"))
        if control:
            candidate_rssi = _nonzero_number(sample.get("candidate_rssi_dbm", sample.get("candidate_rssi")))
            if candidate_rssi is not None:
                candidate_sum += candidate_rssi
                candidate_count += 1
                candidate_average = candidate_sum / candidate_count
        request = str(sample.get("voice_request", sample.get("request", "IDLE"))).upper()
        pending = any(_boolean(sample.get(key)) for key in (
            "pending_request", "request_pending", "voice_request_pending"))
        voice_suppressed = state == 3 or _boolean(sample.get("voice")) or _boolean(sample.get("ptt"))
        voice_suppressed = voice_suppressed or request in ("WAIT", "QUEUED", "TALK") or pending
        control_suppressed = not control
        suppressed = control_suppressed or voice_suppressed
        if voice_suppressed:
            suppression_reason = "voice/PTT/pending request"
        elif control_suppressed:
            suppression_reason = "control channel not active"
        else:
            suppression_reason = None
        weak = weak_since is not None and anchor_average is not None and anchor_average < recovery
        weak_duration = max(0.0, now - weak_since) if weak else 0.0
        fresh = last_rssi_t is not None and 0 <= now - last_rssi_t <= freshness
        candidate_margin = None
        candidate_ok = False
        if anchor_average is not None and candidate_average is not None:
            candidate_margin = candidate_average - anchor_average
            candidate_ok = candidate_average >= threshold and candidate_margin >= hysteresis
        probe_requested = bool(
            weak and weak_duration >= persistence and fresh and
            not suppressed and candidate_verified
        )
        swap = bool(probe_requested and candidate_ok)
        if suppressed:
            reason = "suppressed: " + suppression_reason
        elif not weak:
            reason = "anchor is not weak or has recovered"
        elif weak_duration < persistence:
            reason = "weak persistence has not reached 2 s"
        elif not fresh:
            reason = "last nonzero RSSI sample is stale"
        elif not candidate_verified:
            reason = "candidate identity is not verified"
        elif not candidate_ok:
            reason = "candidate margin or threshold is insufficient"
        elif probe_requested:
            reason = "probe requested; verified candidate has sufficient margin"
        else:
            reason = "no eligible probe"
        result = {
            "anchor_average_dbm": anchor_average,
            "candidate_average_dbm": candidate_average,
            "anchor_weak": weak,
            "weak_since": weak_since,
            "weak_duration_s": weak_duration,
            "last_rssi_t": last_rssi_t,
            "last_rssi_age_s": max(0.0, now - last_rssi_t) if last_rssi_t is not None else None,
            "fresh": fresh,
            "suppressed": suppressed,
            "suppression_reason": suppression_reason,
            "candidate_verified": candidate_verified,
            "candidate_margin_db": candidate_margin,
            "candidate_acceptable": candidate_ok,
            "probe_requested": probe_requested,
            "swap": swap,
            "reason": reason,
            "nonzero_rssi_samples": anchor_count,
            "nonzero_candidate_samples": candidate_count,
            "threshold_dbm": threshold,
            "hysteresis_db": hysteresis,
            "recovery_threshold_dbm": recovery,
            "weak_persistence_s": persistence,
            "freshness_s": freshness,
        }
    if not final:
        result = {
            "anchor_average_dbm": None, "candidate_average_dbm": None,
            "anchor_weak": False, "weak_since": None, "weak_duration_s": 0.0,
            "last_rssi_t": None, "last_rssi_age_s": None, "fresh": False,
            "suppressed": False, "suppression_reason": None,
            "candidate_verified": False, "candidate_margin_db": None,
            "candidate_acceptable": False, "probe_requested": False, "swap": False,
            "reason": "no synthetic samples", "nonzero_rssi_samples": 0,
            "nonzero_candidate_samples": 0, "threshold_dbm": threshold,
            "hysteresis_db": hysteresis, "recovery_threshold_dbm": recovery,
            "weak_persistence_s": persistence, "freshness_s": freshness,
        }
    result["host_model"] = True
    result["synthetic"] = True
    result["label"] = ROAM_SYNTHETIC_LABEL
    return result


def run_roam_scenario(name, samples=None, threshold_dbm=None, hysteresis_db=None):
    key = _canonical_scenario(name)
    definition = ROAM_SCENARIOS[key]
    threshold = definition["threshold_dbm"] if threshold_dbm is None else threshold_dbm
    hysteresis = definition["hysteresis_db"] if hysteresis_db is None else hysteresis_db
    result = evaluate_roam_samples(
        definition["samples"] if samples is None else samples,
        threshold_dbm=threshold,
        hysteresis_db=hysteresis,
    )
    expected_probe = definition["expected_probe"]
    expected_swap = definition["expected_swap"]
    passed = ((expected_probe is None or result["probe_requested"] == expected_probe) and
              (expected_swap is None or result["swap"] == expected_swap))
    observed = "probe + swap" if result["probe_requested"] and result["swap"] else "probe, no swap" if result["probe_requested"] else "no probe"
    result.update(
        scenario=key,
        name=key,
        scenario_label=definition["label"],
        expected=definition["expected"],
        observed=observed,
        passed=passed,
    )
    return result


run_scenario = run_roam_scenario


class RoamScenarioRunner:
    def __init__(self, threshold_dbm=ROAM_THRESHOLD_DBM, hysteresis_db=ROAM_HYSTERESIS_DB):
        self.threshold_dbm = threshold_dbm
        self.hysteresis_db = hysteresis_db

    def run(self, name, threshold_dbm=None, hysteresis_db=None):
        threshold = self.threshold_dbm if threshold_dbm is None else threshold_dbm
        hysteresis = self.hysteresis_db if hysteresis_db is None else hysteresis_db
        return run_roam_scenario(
            name, threshold_dbm=threshold, hysteresis_db=hysteresis)

    def scenarios(self):
        return scenario_list()


class RoamCapture:
    def __init__(self, limit=ROAM_CAPTURE_LIMIT):
        if limit <= 0:
            raise ValueError("capture limit must be positive")
        self.limit = limit
        self.samples = deque(maxlen=limit)
        self.active = False
        self.paused = False
        self.started_at = None
        self.stopped_at = None
        self._active_since = None
        self._elapsed = 0.0
        self._site_identity = None
        self.site_changes = 0

    def start(self, now):
        if not self.active:
            self.active = True
            self.paused = False
            self._active_since = now
            if self.started_at is None:
                self.started_at = now
            self.stopped_at = None

    def pause(self, now):
        if self.active:
            self._elapsed += max(0.0, now - self._active_since)
            self.active = False
            self.paused = True
            self._active_since = None

    def resume(self, now):
        if not self.active:
            self.start(now)

    def stop(self, now):
        if self.active:
            self._elapsed += max(0.0, now - self._active_since)
        if self.active or self.paused:
            self.active = False
            self.paused = False
            self._active_since = None
            self.stopped_at = now

    def clear(self):
        self.samples.clear()
        self.active = False
        self.paused = False
        self.started_at = None
        self.stopped_at = None
        self._active_since = None
        self._elapsed = 0.0
        self._site_identity = None
        self.site_changes = 0

    def append(self, state, now):
        if not self.active:
            return
        sample = capture_sample(state, now)
        self.samples.append(sample)
        identity = site_identity(sample, self._site_identity)
        if site_known(identity):
            if self._site_identity is not None and site_known(self._site_identity) and identity != self._site_identity:
                self.site_changes += 1
            self._site_identity = identity

    def duration(self, now):
        elapsed = self._elapsed
        if self.active and self._active_since is not None:
            elapsed += max(0.0, now - self._active_since)
        return elapsed

    def summary(self):
        values = [_nonzero_number(sample.get("rssi_dbm")) for sample in self.samples]
        values = [value for value in values if value is not None]
        return {
            "site_changes": self.site_changes,
            "site_change_count": self.site_changes,
            "min_rssi_dbm": min(values) if values else None,
            "max_rssi_dbm": max(values) if values else None,
        }

    def snapshot(self, now, mode):
        return {
            "mode": mode,
            "active": self.active,
            "paused": self.paused,
            "status": "capturing" if self.active else "paused" if self.paused else "stopped",
            "count": len(self.samples),
            "sample_count": len(self.samples),
            "limit": self.limit,
            "started_at": self.started_at,
            "stopped_at": self.stopped_at,
            "duration": self.duration(now),
            "samples": [dict(sample) for sample in self.samples],
            "summary": self.summary(),
        }

    def csv(self):
        return capture_csv(self.samples)


class DashboardModel:
    def __init__(self, port=None, interval=1.0, history_limit=120, event_limit=80,
                 clock=time.time, traffic_history_limit=100, site_history_limit=100,
                 roam_capture_limit=ROAM_CAPTURE_LIMIT):
        self.port = port
        self.interval = interval
        self.clock = clock
        self._history = deque(maxlen=history_limit)
        self._events = deque(maxlen=event_limit)
        self._captures = {
            "live": RoamCapture(roam_capture_limit),
            "demo": RoamCapture(roam_capture_limit),
        }
        self._capture_requested = {"live": False, "demo": False}
        self._bench_results = {"live": None, "demo": None}
        self._traffic_histories = {
            "live": deque(maxlen=traffic_history_limit),
            "demo": deque(maxlen=traffic_history_limit),
        }
        self._site_histories = {
            "live": deque(maxlen=site_history_limit),
            "demo": deque(maxlen=site_history_limit),
        }
        self._active_call = None
        self._active_site = None
        self._site_identity = None
        self._traffic_mode = "live"
        self._lock = threading.RLock()
        self._mode = "disconnected"
        self._current = empty_state()
        self._raw = {"p25_trunk": {}, "core": {}}
        self._previous = None
        self._updated = None
        self._last_error = None
        self._version = {}

    def _finish_traffic(self, now):
        if self._active_call is None:
            return
        self._active_call.update(
            active=False,
            end=now,
            duration=max(0.0, now - self._active_call["start"]),
        )
        self._active_call = None

    def _finish_site(self, now):
        if self._active_site is None:
            return
        self._active_site.update(
            active=False,
            end=now,
            duration=max(0.0, now - self._active_site["start"]),
        )
        self._active_site = None

    def _start_site(self, identity, state, now):
        self._active_site = new_site_segment(identity, state, now)
        self._site_histories[self._traffic_mode].appendleft(self._active_site)

    def _update_site(self, state, now, changed_mode=False):
        identity = site_identity(state, self._site_identity)
        if changed_mode:
            self._site_identity = identity
            if site_known(identity):
                self._start_site(identity, state, now)
            return None
        if self._site_identity is None:
            self._site_identity = identity
            if site_known(identity):
                self._start_site(identity, state, now)
            return None
        if identity == self._site_identity:
            if self._active_site is not None:
                self._active_site["duration"] = max(0.0, now - self._active_site["start"])
                if state.get("rssi_dbm") is not None:
                    self._active_site["rssi_dbm"] = state.get("rssi_dbm")
            return None
        old_label = site_label(self._site_identity)
        self._finish_site(now)
        self._site_identity = identity
        if site_known(identity):
            self._start_site(identity, state, now)
        return old_label, site_label(identity)

    def _update_traffic(self, state, now):
        if state.get("state") != 3:
            self._finish_traffic(now)
            return
        if self._active_call is not None:
            candidate = new_traffic_call(state, now)
            if traffic_identity(self._active_call) == traffic_identity(candidate):
                update_traffic_call(self._active_call, state, now)
                return
        self._finish_traffic(now)
        self._active_call = new_traffic_call(state, now)
        self._traffic_histories[self._traffic_mode].appendleft(self._active_call)

    def _event(self, message, now):
        self._events.append({"t": now, "message": message})

    def _bench_mode(self, mode=None):
        if mode is not None:
            if mode not in self._captures:
                raise ValueError("bench mode must be live or demo")
            return mode
        if self._mode in self._captures:
            return self._mode
        return self._traffic_mode if self._traffic_mode in self._captures else "live"

    def _sync_capture_mode(self, now):
        for mode, capture in self._captures.items():
            if mode == self._mode and self._capture_requested[mode]:
                capture.resume(now)
            else:
                capture.pause(now)

    def _bench_snapshot_locked(self, mode=None):
        selected = self._bench_mode(mode)
        capture = self._captures[selected]
        result = self._bench_results[selected]
        bench = capture.snapshot(self.clock(), selected)
        bench.update(
            source_mode=self._mode,
            scenarios=scenario_list(),
            last_result=dict(result) if result is not None else None,
            bridge_required=self._mode == "disconnected",
            capture_active=capture.active,
            capture_count=len(capture.samples),
            capture_duration=capture.duration(self.clock()),
        )
        return bench

    def bench_snapshot(self, mode=None):
        with self._lock:
            return self._bench_snapshot_locked(mode)

    def start_capture(self, mode=None, now=None):
        now = self.clock() if now is None else now
        with self._lock:
            if self._mode == "disconnected":
                raise ValueError("capture requires live or demo data")
            selected = self._bench_mode(mode)
            self._capture_requested[selected] = True
            self._sync_capture_mode(now)
            return self._bench_snapshot_locked(selected)

    def stop_capture(self, mode=None, now=None):
        now = self.clock() if now is None else now
        with self._lock:
            selected = self._bench_mode(mode)
            self._capture_requested[selected] = False
            self._captures[selected].stop(now)
            return self._bench_snapshot_locked(selected)

    def clear_capture(self, mode=None):
        with self._lock:
            selected = self._bench_mode(mode)
            self._capture_requested[selected] = False
            self._captures[selected].clear()
            self._bench_results[selected] = None
            return self._bench_snapshot_locked(selected)

    def capture_csv(self, mode=None):
        with self._lock:
            return self._captures[self._bench_mode(mode)].csv()

    def run_scenario(self, name, mode=None, threshold_dbm=None, hysteresis_db=None):
        with self._lock:
            selected = self._bench_mode(mode)
            result = run_roam_scenario(
                name, threshold_dbm=threshold_dbm, hysteresis_db=hysteresis_db)
            self._bench_results[selected] = result
            return result

    def update(self, p25, core, version=None, demo=False, now=None):
        now = self.clock() if now is None else now
        state = normalize_views(p25, core)
        mode = "demo" if demo else "live"
        prefix = "DEMO " if demo else ""
        with self._lock:
            changed_mode = self._mode != mode
            if changed_mode:
                self._finish_site(now)
                self._finish_traffic(now)
                self._traffic_mode = mode
                self._site_identity = None
                self._mode = mode
                self._sync_capture_mode(now)
            previous = None if changed_mode else self._previous
            if previous is not None:
                if previous.get("state") != state.get("state"):
                    old = STATE_NAMES.get(previous.get("state"), str(previous.get("state")))
                    new = STATE_NAMES.get(state.get("state"), str(state.get("state")))
                    self._event(prefix + "State: " + old + " → " + new, now)
                changed = [key for key in COUNTER_KEYS if previous.get(key) != state.get(key)]
                if changed:
                    self._event(prefix + "Counters: " + ", ".join(
                        "%s %s → %s" % (key, previous.get(key), state.get(key)) for key in changed), now)
            elif changed_mode:
                self._event(prefix + ("synthetic data received; not radio data" if demo else "radio data received"), now)
            site_change = self._update_site(state, now, changed_mode)
            if site_change is not None:
                self._event(prefix + "Site change: " + site_change[0] + " → " + site_change[1], now)
            self._mode = mode
            self._current = state
            self._raw = {"p25_trunk": dict(p25), "core": dict(core)}
            self._previous = state
            self._updated = now
            self._last_error = None
            self._version = dict(version or {})
            self._history.append(history_sample(state, now))
            self._captures[mode].append(state, now)
            self._update_traffic(state, now)

    def disconnect(self, error):
        with self._lock:
            now = self.clock()
            self._finish_site(now)
            self._finish_traffic(now)
            self._site_identity = None
            changed = self._mode != "disconnected" or self._last_error != error
            self._mode = "disconnected"
            self._sync_capture_mode(now)
            self._current = empty_state()
            self._raw = {"p25_trunk": {}, "core": {}}
            self._previous = None
            self._updated = None
            self._last_error = error
            if changed:
                self._event("Disconnected: " + str(error), now)

    def snapshot(self):
        with self._lock:
            return {
                "mode": self._mode,
                "demo": self._mode == "demo",
                "port": self.port if self._mode == "live" else None,
                "updated": self._updated,
                "last_error": self._last_error,
                "interval": self.interval,
                "state": dict(self._current),
                "raw_data": {section: dict(values) for section, values in self._raw.items()},
                "site_history": [dict(item) for item in self._site_histories[self._traffic_mode]],
                "traffic": dict(self._active_call) if self._active_call is not None else None,
                "traffic_history": [dict(item) for item in self._traffic_histories[self._traffic_mode]],
                "history": [dict(item) for item in self._history],
                "events": [dict(item) for item in reversed(self._events)],
                "version": dict(self._version),
                "roam_bench": self._bench_snapshot_locked(self._traffic_mode),
            }


def demo_views(tick):
    tick = max(1, int(tick))
    blocks = 100 + tick // 2
    failed = tick // 17
    call_index = tick // 9
    unit_call = int(call_index % 4 == 3)
    state = 3 if tick % 9 == 0 else 1 if tick % 9 == 1 else 2
    voice_hz = 855512500 + (call_index % 2) * 12500
    if call_index % 3 == 2:
        voice_hz += 12500
    values = {
        "state": state, "on": 1, "cc": 0, "cc_hz": 851033125,
        "voice_hz": voice_hz if state == 3 else 0, "rfss": 2, "site": 4 if tick < 12 else 5,
        "wacn": 0xABCDE, "sysid": 0x2A5, "nac": 0x293,
        "tg": 0 if unit_call else 200 + call_index % 3,
        "src": 1000 + call_index, "dst": 7000000 + call_index if unit_call else 0,
        "unit_call": unit_call, "enc": int(call_index % 3 == 2),
        "blocks": blocks, "crc_fail": failed, "crc_taken": tick // 23,
        "cc_lost": tick // 13, "hunts": tick // 11, "fallback": int(tick % 31 == 0),
        "wrong_sys": 0, "retunes": tick // 19, "untuned": 0, "skips": tick // 29,
    }
    p25 = {"p25t." + key: str(value) for key, value in values.items()}
    return p25, {"rssi_dbm": str(-72 - tick % 7)}


class DemoPoller:
    def __init__(self, model):
        self.model = model
        self.tick = 0
        self.stop_event = threading.Event()

    def poll_once(self):
        self.tick += 1
        p25, core = demo_views(self.tick)
        self.model.update(p25, core, demo=True)
        return True

    def run(self):
        while not self.stop_event.is_set():
            self.poll_once()
            self.stop_event.wait(self.model.interval)

    def stop(self):
        self.stop_event.set()


class LivePoller:
    def __init__(self, model, link_factory=None):
        self.model = model
        self.link_factory = link_factory
        self.link = None
        self.version = None
        self.stop_event = threading.Event()

    def _open(self):
        if self.link_factory is not None:
            return self.link_factory()
        from rfoundry_debug import DebugLink
        return DebugLink(self.model.port, timeout=1.0)

    def _close(self):
        if self.link is not None:
            try:
                self.link.close()
            except Exception:
                pass
            self.link = None

    def poll_once(self):
        try:
            if self.link is None:
                self.link = self._open()
            p25 = self.link.view_prefix("p25_trunk", "p25t.")
            core = self.link.view_prefix("core", "rssi")
            if self.version is None:
                try:
                    self.version = self.link.version()
                except Exception:
                    self.version = {}
            self.model.update(p25, core, version=self.version)
            return True
        except Exception as exc:
            self._close()
            self.model.disconnect(str(exc))
            return False

    def run(self):
        try:
            while not self.stop_event.is_set():
                self.poll_once()
                self.stop_event.wait(self.model.interval)
        finally:
            self._close()

    def stop(self):
        self.stop_event.set()


class DashboardServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, model):
        self.model = model
        self.html = HTML_PATH.read_bytes()
        super().__init__(address, DashboardHandler)


class DashboardHandler(BaseHTTPRequestHandler):
    get_paths = frozenset({
        "/api/bench/capture.csv", "/api/bench/csv", "/api/roam_bench/capture.csv",
        "/api/bench/scenarios", "/api/roam_bench/scenarios",
    })
    post_paths = frozenset({
        "/api/bench/start", "/api/bench/stop", "/api/bench/clear",
        "/api/roam_bench/start", "/api/roam_bench/stop", "/api/roam_bench/clear",
        "/api/bench/scenario", "/api/bench/scenarios/run", "/api/roam_bench/scenario",
    })
    actions = {
        "/api/bench/start": "start",
        "/api/bench/stop": "stop",
        "/api/bench/clear": "clear",
        "/api/roam_bench/start": "start",
        "/api/roam_bench/stop": "stop",
        "/api/roam_bench/clear": "clear",
    }
    scenario_paths = frozenset({
        "/api/bench/scenario", "/api/bench/scenarios/run", "/api/roam_bench/scenario",
    })

    @classmethod
    def _allowed_methods(cls, path):
        methods = []
        if path in cls.get_paths:
            methods.append("GET")
        if path in cls.post_paths:
            methods.append("POST")
        return tuple(methods)

    def _method_not_allowed(self, methods):
        self.send_response(405)
        self.send_header("Allow", ", ".join(methods))
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _reject_wrong_method(self, path, method):
        allowed = self._allowed_methods(path)
        if allowed and method not in allowed:
            self._method_not_allowed(allowed)
            return True
        return False

    def _send(self, body, content_type, extra_headers=None):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, payload):
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self._send(body, "application/json; charset=utf-8")

    def do_GET(self):
        parsed = urlsplit(self.path)
        path = parsed.path
        if self._reject_wrong_method(path, "GET"):
            return
        if path == "/api/state":
            self._json(self.server.model.snapshot())
        elif path in ("/api/bench/capture.csv", "/api/bench/csv", "/api/roam_bench/capture.csv"):
            mode = parse_qs(parsed.query).get("mode", [None])[0]
            try:
                body = self.server.model.capture_csv(mode=mode).encode("utf-8")
            except ValueError as exc:
                self.send_error(400, str(exc))
                return
            self._send(body, "text/csv; charset=utf-8", {
                "Content-Disposition": "attachment; filename=p25t-roam-bench.csv",
            })
        elif path in ("/api/bench/scenarios", "/api/roam_bench/scenarios"):
            self._json({"scenarios": scenario_list(), "label": ROAM_SYNTHETIC_LABEL})
        elif path in ("/", "/index.html"):
            self._send(self.server.html, "text/html; charset=utf-8")
        else:
            self.send_error(404, "Not found")

    def do_POST(self):
        path = urlsplit(self.path).path
        if self._reject_wrong_method(path, "POST"):
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 0:
                raise ValueError("Content-Length must not be negative")
            if path in self.actions:
                action = self.actions[path]
                method = getattr(self.server.model, action + "_capture")
                bench = method()
                self._json({"ok": True, "roam_bench": bench})
                return
            if path in self.scenario_paths:
                if length > 16384:
                    self.send_error(413, "Request too large")
                    return
                raw = self.rfile.read(length) if length else b"{}"
                request = json.loads(raw.decode("utf-8") or "{}")
                if not isinstance(request, dict):
                    raise ValueError("scenario request must be a JSON object")
                name = request.get("scenario", request.get("name"))
                if not name:
                    raise ValueError("scenario name is required")
                result = self.server.model.run_scenario(
                    name,
                    threshold_dbm=request.get("threshold_dbm"),
                    hysteresis_db=request.get("hysteresis_db"),
                )
                self._json({
                    "ok": True,
                    "result": result,
                    "passed": result["passed"],
                    "observed": result["observed"],
                    "roam_bench": self.server.model.bench_snapshot(),
                })
                return
            self.send_error(404, "Not found")
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self.send_error(400, str(exc))

    def _other_method(self):
        path = urlsplit(self.path).path
        allowed = self._allowed_methods(path)
        if allowed:
            self._method_not_allowed(allowed)
        else:
            self.send_error(404, "Not found")

    do_PUT = _other_method
    do_DELETE = _other_method
    do_PATCH = _other_method
    do_OPTIONS = _other_method


def main(argv=None):
    parser = argparse.ArgumentParser(description="Read-only P25T roam monitor dashboard")
    parser.add_argument("--port", help="debug-link serial device or serial URL, for example COM3")
    parser.add_argument("--http-port", type=int, default=8765)
    parser.add_argument("--demo", action="store_true", help="serve labelled synthetic data without a radio")
    parser.add_argument("--interval", type=float, default=1.0, help="poll interval in seconds")
    args = parser.parse_args(argv)
    if args.interval <= 0:
        parser.error("--interval must be greater than zero")
    model = DashboardModel(port=args.port, interval=args.interval)
    poller = DemoPoller(model) if args.demo else LivePoller(model)
    server = DashboardServer(("127.0.0.1", args.http_port), model)
    thread = threading.Thread(target=poller.run, name="p25t-poller", daemon=True)
    thread.start()
    print("P25T dashboard: http://127.0.0.1:%d/ (%s)" % (args.http_port, "DEMO" if args.demo else "live"), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        poller.stop()
        thread.join(timeout=2.0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
