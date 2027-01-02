# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors
# Copyright (c) 2027 Rodney Grech
"""Local browser controls using RadioFoundry's existing serial debug client."""
import argparse
import base64
import json
import mimetypes
import os
import secrets
import struct
import subprocess
import sys
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cps_fast import FastLink, CMD as CODEPLUG_CMD, OP_INFO, OP_SUMS, OP_READ
from rfoundry_debug import DebugLink, to_rgb, AIR, AIR_OP_VOICE_START, AIR_OP_VOICE_READ, AIR_OP_VOICE_STOP

ROOT = Path(__file__).resolve().parent
try:
    SITE_NAMES = json.loads((ROOT / "site-names.json").read_text(encoding="utf-8"))
except FileNotFoundError:
    SITE_NAMES = {}
TOOLS_ROOT = Path(os.environ.get("RFOUNDRY_WEB_TOOLS", str(
    Path(sys.modules[DebugLink.__module__].__file__).resolve().parents[1] / "build" / "site"))).resolve()
TOKEN = secrets.token_urlsafe(24)
LOCK = threading.Lock()
LINK = None
PORT = "COM4"
LISTENING = False
LISTEN_OWNER = None
VOICE_AT = 0
KEYS = {"up", "down", "left", "right", "ok", "back", "star", "hash", *map(str, range(10))}


CONTACT_LABELS = {"groups": {}, "units": {}}


def contact_decoder(data=None):
    records = TOOLS_ROOT.parents[1] / "site/static/js/codeplug/records.js"
    command = ["node", str(ROOT / "contact-labels.mjs"), str(records)]
    if data is None:
        command.append("--layout")
    result = subprocess.run(command, input=data, capture_output=True, check=True, timeout=5)
    return json.loads(result.stdout)


class ContactReader(FastLink):
    def __init__(self, link):
        super().__init__(None)
        self.link = link

    def request(self, op, payload=b"", timeout=None, tries=3, cmd=CODEPLUG_CMD):
        if cmd != CODEPLUG_CMD or op not in (OP_INFO, OP_SUMS, OP_READ):
            raise ValueError("Contact lookup is read-only")
        return self.link.request(cmd, bytes([op]) + bytes(payload), timeout=timeout)


def read_contact_labels(link):
    layout = contact_decoder()
    start, end = layout["start"], layout["start"] + layout["size"] * layout["count"]
    image = ContactReader(link).read_image([(start, end)])
    return contact_decoder(bytes(image[start:end]))


def digital_label(status, labels):
    mode = str(status.get("mode", "")).lower()
    if mode == "p25":
        call = status.get("p25_trunk", {})
        key = "p25t.dst" if str(call.get("p25t.unit_call", "0")) == "1" else "p25t.tg"
        number = int(call.get(key, 0))
        group = key.endswith("tg")
        if str(call.get("p25t.on", "1")) != "1":
            conventional = status.get("p25", {})
            number = int(conventional.get("p25.dst", 0))
            group = str(conventional.get("p25.unit", "0")) != "1"
        name = labels["groups" if group else "units"].get(str(number), "")
    elif mode == "dmr":
        call = status.get("dmr_call", {})
        prefix = "call" if int(call.get("call.dst", 0)) else "last"
        number = int(call.get(prefix + ".dst", 0))
        group = str(call.get(prefix + ".group", "1")) == "1"
        name = call.get(prefix + ".dst_name", "") or labels["groups" if group else "units"].get(str(number), "")
    else:
        return None
    return {"id": number, "name": name, "group": group}


BATTERY_LINK = None
BATTERY_AT = 0
BATTERY_CACHE = None


def battery_status(link):
    """Battery changes slowly; avoid competing with voice polls on every refresh."""
    global BATTERY_LINK, BATTERY_AT, BATTERY_CACHE
    now = time.monotonic()
    if link is not BATTERY_LINK or now - BATTERY_AT >= 15:
        BATTERY_LINK, BATTERY_AT, BATTERY_CACHE = link, now, None
        try:
            values = link.view_prefix("features", "battery", limit=120)
            percent = int(values.get("battery_pct", -1))
            if values.get("battery") not in (None, "none") and 0 <= percent <= 100:
                BATTERY_CACHE = {"percent": percent}
                millivolts = int(values.get("battery_mv", 0))
                if millivolts > 0:
                    BATTERY_CACHE["millivolts"] = millivolts
        except Exception:
            pass
    return BATTERY_CACHE


def png(info, data):
    w, h, rows = to_rgb(info, data, crop=True)
    def chunk(kind, payload):
        body = kind + payload
        return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(b"\0" + row for row in rows))) + chunk(b"IEND", b""))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, status, data, mime="application/json"):
        if isinstance(data, dict):
            data = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN" if self.path.startswith("/workbench/") else "DENY")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def trusted(self):
        return self.headers.get("Host") in {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}

    def do_GET(self):
        global VOICE_AT
        if not self.trusted():
            return self.reply(403, {"error": "Use localhost"})
        if self.path.startswith("/workbench/"):
            relative = unquote(urlsplit(self.path).path[len("/workbench/"):])
            path = (TOOLS_ROOT / relative).resolve()
            if not path.is_relative_to(TOOLS_ROOT):
                return self.reply(404, {"error": "Not found"})
            if path.is_dir():
                path = path / "index.html"
            if not path.is_file():
                return self.reply(404, {"error": "Web tools are not built. Run site/build.py from this checkout."})
            mime = {".js": "text/javascript", ".mjs": "text/javascript", ".wasm": "application/wasm"}.get(
                path.suffix, mimetypes.guess_type(str(path))[0] or "application/octet-stream")
            data = path.read_bytes()
            if path.suffix == ".html" and "embedded=1" in urlsplit(self.path).query.split("&"):
                style = ("<style id=\"console-embedded-tools\">"
                         ".site-header,.site-footer,.page-head{display:none!important}"
                         "main>.section:has(#flasher),main>.section:has(#editor){padding:0;max-width:none}"
                         "body{background:#111315}#flasher,#editor{margin:0}"
                         ".flasher>p:has(a[href^=\"#sim\"]){display:none!important}"
                         "</style>")
                data = data.replace(b"</head>", style.encode() + b"</head>", 1)
            return self.reply(200, data, mime)
        asset = urlsplit(self.path).path
        if asset in ("/icon.svg", "/manifest.webmanifest"):
            mime = "image/svg+xml" if asset.endswith(".svg") else "application/manifest+json"
            return self.reply(200, (ROOT / asset[1:]).read_bytes(), mime)
        if self.path == "/":
            html = (ROOT / "index.html").read_text(encoding="utf-8").replace("__TOKEN__", TOKEN)
            return self.reply(200, html.encode(), "text/html; charset=utf-8")
        if self.path == "/api/health":
            return self.reply(200, {"connected": LINK is not None, "port": PORT})
        if self.path in {"/audio.mjs", "/voice-packets.mjs", "/pcm-worklet.mjs", "/pcm-stream.mjs"} or self.path.startswith("/vendor/vocoder/"):
            path = (ROOT / self.path.lstrip("/")).resolve()
            allowed = ROOT / "vendor" / "vocoder" if self.path.startswith("/vendor/") else ROOT
            if not path.is_relative_to(allowed) or not path.is_file():
                return self.reply(404, {"error": "Not found"})
            mime = "application/wasm" if path.suffix == ".wasm" else "text/javascript" if path.suffix in {".js", ".mjs"} else "text/plain"
            return self.reply(200, path.read_bytes(), mime)
        if self.path.startswith("/api/"):
            if self.headers.get("X-Control-Token") != TOKEN:
                return self.reply(403, {"error": "Open the control page first"})
            try:
                with LOCK:
                    if LINK is None:
                        raise RuntimeError("Disconnected. Press Connect.")
                    if self.path == "/api/screen":
                        if LISTENING:
                            raise RuntimeError("Live audio has priority. Stop listening to refresh the screen.")
                        info, data, stable = LINK.screenshot(tries=2)
                        return self.reply(200, png(info, data), "image/png")
                    if self.path == "/api/voice":
                        if not LISTENING:
                            raise RuntimeError("Listening is off.")
                        if LISTEN_OWNER != self.headers.get("X-Listener-ID", "legacy"):
                            raise RuntimeError("Another browser tab is listening. Stop it before starting here.")
                        VOICE_AT = time.monotonic()
                        data = LINK.request(AIR, bytes([AIR_OP_VOICE_READ]))[1]
                        return self.reply(200, {"packet": base64.b64encode(data).decode()})
                    if self.path == "/api/status":
                        status = LINK.view_section("core")[2]
                        status["battery"] = battery_status(LINK)
                        if str(status.get("mode", "")).lower() == "p25":
                            try:
                                trunk = LINK.view_section("p25_trunk")[2]
                                status["p25_trunk"] = trunk
                                if str(trunk.get("p25t.on", "0")) != "1":
                                    status["p25"] = LINK.view_section("p25")[2]
                                key = ":".join(str(int(trunk.get("p25t." + field, -1)))
                                               for field in ("wacn", "sysid", "rfss", "site"))
                                status["site_name"] = SITE_NAMES.get(key)
                            except Exception as exc:
                                status["p25_trunk_error"] = str(exc)
                        if str(status.get("mode", "")).lower() == "dmr":
                            try:
                                status["dmr_call"] = LINK.view_section("dmr_call")[2]
                            except Exception:
                                status["dmr_call"] = {}
                        status["digital_label"] = digital_label(status, CONTACT_LABELS)
                        return self.reply(200, status)
            except Exception as exc:
                return self.reply(503, {"error": str(exc)})
        self.reply(404, {"error": "Not found"})

    def do_POST(self):
        global LINK, LISTENING, CONTACT_LABELS, LISTEN_OWNER, VOICE_AT
        if not self.trusted() or self.headers.get("X-Control-Token") != TOKEN:
            return self.reply(403, {"error": "Open the control page first"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 <= length <= 512:
                raise ValueError("Invalid request length")
            args = json.loads(self.rfile.read(length) or b"{}")
            with LOCK:
                if self.path == "/api/connect":
                    if LINK is None:
                        new = DebugLink(PORT)
                        try:
                            new.view_section("core")
                        except Exception:
                            new.close()
                            raise
                        LINK = new
                        try:
                            CONTACT_LABELS = read_contact_labels(new)
                        except Exception:
                            CONTACT_LABELS = {"groups": {}, "units": {}}
                elif self.path == "/api/disconnect":
                    if LINK is not None:
                        old = LINK
                        was_listening = LISTENING
                        LINK = None
                        LISTENING = False
                        LISTEN_OWNER = None
                        try:
                            if was_listening:
                                old.request(AIR, bytes([AIR_OP_VOICE_STOP]))
                        finally:
                            try:
                                old.close()
                            finally:
                                old.s.close()
                elif self.path == "/api/listen":
                    if LINK is None:
                        raise RuntimeError("Disconnected. Press Connect.")
                    on = args.get("on")
                    if type(on) is not bool:
                        raise ValueError("Invalid listening state")
                    owner = self.headers.get("X-Listener-ID", "legacy")
                    if on and LISTENING and LISTEN_OWNER != owner and time.monotonic() - VOICE_AT < 5:
                        raise RuntimeError("Another browser tab is listening. Stop it before starting here.")
                    if not on and LISTENING and LISTEN_OWNER != owner:
                        return self.reply(200, {"ok": True})
                    if on:
                        features = LINK.version().get("features", "")
                        if "VOICE_STREAM" not in features.split(","):
                            raise RuntimeError("Voice export is unavailable. The experimental firmware must be installed first.")
                        try:
                            LINK.request(AIR, bytes([AIR_OP_VOICE_START]))
                        except Exception as exc:
                            raise RuntimeError("Voice export is unavailable. The experimental firmware must be installed first.") from exc
                        LISTENING = True
                        LISTEN_OWNER, VOICE_AT = owner, time.monotonic()
                    else:
                        try:
                            LINK.request(AIR, bytes([AIR_OP_VOICE_STOP]))
                        finally:
                            LISTENING = False
                            LISTEN_OWNER = None
                elif self.path == "/api/key":
                    if LINK is None:
                        raise RuntimeError("Disconnected. Press Connect.")
                    key = args.get("key")
                    if key not in KEYS:
                        raise ValueError("Unsupported key")
                    LINK.key(key)
                elif self.path == "/api/channel":
                    if LINK is None:
                        raise RuntimeError("Disconnected. Press Connect.")
                    step = args.get("step")
                    if type(step) is not int or step not in (-1, 1):
                        raise ValueError("Invalid channel step")
                    LINK.channel_step(step)
                else:
                    return self.reply(404, {"error": "Not found"})
            self.reply(200, {"ok": True, "connected": LINK is not None, "port": PORT})
        except Exception as exc:
            self.reply(400, {"error": str(exc)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", default="COM4")
    parser.add_argument("--http-port", type=int, default=8765)
    args = parser.parse_args()
    PORT = args.port
    server = ThreadingHTTPServer(("127.0.0.1", args.http_port), Handler)
    print(f"Radio control: http://127.0.0.1:{args.http_port}/ ({PORT})", flush=True)
    try:
        server.serve_forever()
    finally:
        if LINK is not None:
            LINK.close()
        server.server_close()
