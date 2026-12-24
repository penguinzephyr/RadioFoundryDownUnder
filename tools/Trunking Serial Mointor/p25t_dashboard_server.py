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
    "retunes", "untuned", "skips",
)
COUNTER_KEYS = (
    "blocks", "crc_fail", "crc_taken", "cc_lost", "hunts", "fallback", "wrong_sys",
    "retunes", "untuned", "skips",
)
STATE_NAMES = {0: "Off", 1: "Hunting", 2: "Control channel", 3: "Voice channel"}
HISTORY_KEYS = ("rssi_dbm", "blocks", "crc_fail", "crc_taken", "crc_health")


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


class DashboardModel:
    def __init__(self, port=None, interval=1.0, history_limit=120, event_limit=80, clock=time.time):
        self.port = port
        self.interval = interval
        self.clock = clock
        self._history = deque(maxlen=history_limit)
        self._events = deque(maxlen=event_limit)
        self._lock = threading.RLock()
        self._mode = "disconnected"
        self._current = empty_state()
        self._previous = None
        self._updated = None
        self._last_error = None
        self._version = {}

    def _event(self, message, now):
        self._events.append({"t": now, "message": message})

    def update(self, p25, core, version=None, demo=False, now=None):
        now = self.clock() if now is None else now
        state = normalize_views(p25, core)
        mode = "demo" if demo else "live"
        prefix = "DEMO " if demo else ""
        with self._lock:
            changed_mode = self._mode != mode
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
            self._mode = mode
            self._current = state
            self._previous = state
            self._updated = now
            self._last_error = None
            self._version = dict(version or {})
            self._history.append(history_sample(state, now))

    def disconnect(self, error):
        with self._lock:
            changed = self._mode != "disconnected" or self._last_error != error
            self._mode = "disconnected"
            self._current = empty_state()
            self._previous = None
            self._updated = None
            self._last_error = error
            if changed:
                self._event("Disconnected: " + str(error), self.clock())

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
                "history": [dict(item) for item in self._history],
                "events": [dict(item) for item in reversed(self._events)],
                "version": dict(self._version),
            }


def demo_views(tick):
    tick = max(1, int(tick))
    blocks = 100 + tick // 2
    failed = tick // 17
    state = 3 if tick % 9 == 0 else 1 if tick % 9 == 1 else 2
    values = {
        "state": state, "on": 1, "cc": 0, "cc_hz": 851033125,
        "voice_hz": 855512500 if state == 3 else 0, "rfss": 2, "site": 4,
        "wacn": 0xABCDE, "sysid": 0x2A5, "nac": 0x293,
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
