#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors
"""Serve a local flasher preview and broker its build requests using the operator's gh login."""

import argparse
import json
import subprocess
import time
import uuid
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from downunder_custom_build import FEATURES, validate

REPO = "penguinzephyr/RadioFoundryDownUnder"
REF = "codex/downunder-custom-builds"
WORKFLOW = "release.yml"


def gh(*args, payload=None):
    return subprocess.run(
        ["gh", *args, "--repo", REPO], input=payload, capture_output=True, text=True,
        timeout=25, check=True,
    ).stdout


class Preview(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=self.server_directory, **kwargs)

    def reply(self, status, body, content_type="application/json"):
        if content_type == "application/json":
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if (self.path != "/custom-build/builds" or self.headers.get("Host") != self.server.authority or
                self.headers.get("Origin") != f"http://{self.server.authority}" or
                self.headers.get_content_type() != "application/json"):
            return self.reply(403, {"detail": "Open the local preview URL to request a custom build."})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 4096:
                raise ValueError("Invalid request size.")
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict) or body.get("board") != "dm32" or body.get("options"):
                raise ValueError("The preview supports the DM-32UV only.")
            tag = body.get("ref")
            features = validate(tag, body.get("features"))
            job = self.server.job
            if job and self.poll(job)["status"] in ("queued", "running"):
                return self.reply(409, {"detail": "A custom build is already running."})
            request = uuid.uuid4().hex
            gh("workflow", "run", WORKFLOW, "--ref", REF, "--json",
               payload=json.dumps({"downunder_tag": tag, "downunder_features": json.dumps(features),
                                   "downunder_request": request}))
            self.server.job = {"id": request, "submitted": time.monotonic()}
            self.reply(202, {"id": request, "status": "queued"})
        except ValueError as exc:
            self.reply(400, {"detail": str(exc)})
        except (subprocess.SubprocessError, OSError):
            self.reply(502, {"detail": "GitHub Actions request failed. Check the local gh login and branch."})

    def poll(self, job):
        request = job["id"]
        if "result" in job:
            return job["result"]
        if "run" not in job:
            runs = json.loads(gh("run", "list", "--workflow", WORKFLOW, "--branch", REF,
                                 "--event", "workflow_dispatch", "--limit", "30", "--json", "databaseId,displayTitle"))
            run = next((r for r in runs if r["displayTitle"] == f"Down Under custom {request}"), None)
            if not run:
                if time.monotonic() - job["submitted"] > 120:
                    job["result"] = {"status": "failed", "error": "GitHub did not start the custom build."}
                    return job["result"]
                return {"id": request, "status": "queued"}
            job["run"] = str(run["databaseId"])
        run_id = job["run"]
        run = json.loads(gh("run", "view", run_id, "--json", "status,conclusion"))
        if run["status"] != "completed":
            return {"id": request, "status": "running"}
        folder = Path(self.server.artifacts) / request
        if run["conclusion"] == "success":
            folder.mkdir(exist_ok=True)
            gh("run", "download", run_id, "--name", "downunder-custom", "--dir", str(folder))
            base = f"builds/{request}/"
            job["result"] = {"id": request, "status": "done", "manifest": base + "manifest.json",
                             "image": base + "rfoundry_dm32.bin"}
        else:
            logs = gh("run", "view", run_id, "--log-failed")
            limit = [line.split("\t")[-1].strip() for line in logs.splitlines()
                     if "overflowed by" in line or "task(s) over" in line]
            reason = " ".join(limit[-3:]) or "Check feature dependencies and the build log."
            job["result"] = {"status": "failed",
                             "error": f"{reason} https://github.com/{REPO}/actions/runs/{run_id}"}
        return job["result"]

    def do_GET(self):
        path = urlsplit(self.path).path
        if not path.startswith("/custom-build/"):
            return super().do_GET()
        if self.headers.get("Host") != self.server.authority:
            return self.reply(403, {"detail": "Use the local preview URL."})
        if path == "/custom-build/features":
            return self.reply(200, FEATURES)
        job = self.server.job
        if not job:
            return self.reply(404, {"detail": "Build not found."})
        url = f"/custom-build/builds/{job['id']}"
        try:
            if path == url:
                return self.reply(200, self.poll(job))
            if path in (url + "/manifest.json", url + "/rfoundry_dm32.bin") and job.get("result", {}).get("status") == "done":
                asset = Path(self.server.artifacts) / job["id"] / path.rsplit("/", 1)[1]
                return self.reply(200, asset.read_bytes(), "application/octet-stream")
            return self.reply(404, {"detail": "Build not found."})
        except (subprocess.SubprocessError, OSError):
            return self.reply(502, {"detail": "Could not retrieve the GitHub build."})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not (args.directory / "flash/index.html").is_file():
        parser.error("Build the static site first.")
    Preview.server_directory = str(args.directory.resolve())
    with TemporaryDirectory(prefix="downunder-custom-") as artifacts, HTTPServer(("127.0.0.1", args.port), Preview) as server:
        server.authority = f"127.0.0.1:{server.server_port}"
        server.artifacts = artifacts
        server.job = None
        print(f"http://{server.authority}/flash/", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
