#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors
"""Read-only P25T monitor bridge and labelled synthetic demo."""
import argparse
import json
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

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


class DashboardModel:
    def __init__(self, port=None, interval=1.0, history_limit=120, event_limit=80,
                 clock=time.time, traffic_history_limit=100, site_history_limit=100):
        self.port = port
        self.interval = interval
        self.clock = clock
        self._history = deque(maxlen=history_limit)
        self._events = deque(maxlen=event_limit)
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
            self._update_traffic(state, now)

    def disconnect(self, error):
        with self._lock:
            now = self.clock()
            self._finish_site(now)
            self._finish_traffic(now)
            self._site_identity = None
            changed = self._mode != "disconnected" or self._last_error != error
            self._mode = "disconnected"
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
    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/api/state":
            body = json.dumps(self.server.model.snapshot(), separators=(",", ":")).encode("utf-8")
            content_type = "application/json; charset=utf-8"
        elif path in ("/", "/index.html"):
            body = self.server.html
            content_type = "text/html; charset=utf-8"
        else:
            self.send_error(404, "Not found")
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)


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
