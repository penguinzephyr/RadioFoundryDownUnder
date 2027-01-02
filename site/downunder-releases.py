#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors
# Copyright (c) 2027 Rodney Grech
"""Copy published stable and development firmware and its verified checksums into the Pages build."""

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

from rfoundry import boards

VERSION = re.compile(r"v(\d+)\.(\d+)(?:\.(\d+))?(?:-dev\.?(\d+))?")


def gh(*args):
    return subprocess.check_output(["gh", *args], text=True)


def main():
    root = Path(sys.argv[1])
    repo = sys.argv[2]
    (mirrored,) = [board for board in boards.BOARDS.values()
                   if getattr(board, "downunder_download", {}).get("pages")]
    board = mirrored.id
    download = mirrored.downunder_download
    hosted_name = f"rfoundry_{board}.bin"
    releases = json.loads(gh("api", "--paginate", "--slurp", f"repos/{repo}/releases?per_page=100"))
    versions = []
    for release in (entry for page in releases for entry in page):
        tag = release["tag_name"]
        match = VERSION.fullmatch(tag)
        assets = {a["name"] for a in release["assets"] if a["state"] == "uploaded"}
        image = f"rfdownunder_{download['model']}_{tag}.bin"
        if image not in assets:
            image = download["legacy"] + ".bin"
        if not match or release["draft"] or not {image, "SHA256SUMS"} <= assets:
            continue
        folder = root / "downunder-firmware" / tag
        folder.mkdir(parents=True, exist_ok=True)
        gh("release", "download", tag, "--repo", repo, "--pattern", image, "--pattern", "SHA256SUMS",
           "--dir", str(folder), "--clobber")
        hashes = [line.split() for line in (folder / "SHA256SUMS").read_text().splitlines()]
        digest = hashlib.sha256((folder / image).read_bytes()).hexdigest()
        if [digest, image] not in hashes:
            raise ValueError(f"{tag}: firmware checksum mismatch")
        if image != hosted_name:
            (folder / image).replace(folder / hosted_name)
        major, minor, patch, dev = match.groups()
        prerelease = bool(release["prerelease"] or dev is not None)
        versions.append(((int(major), int(minor), int(patch or 0), 0 if prerelease else 1, int(dev or 0)),
                         {"version": tag, "prerelease": prerelease, "sha256": digest, "board": board,
                          "notes": release.get("body") or "", "title": release.get("name") or tag,
                          "url": release.get("html_url") or ""}))
    versions.sort(key=lambda item: item[0], reverse=True)
    entries = [entry for _, entry in versions]
    latest = None
    stable = [entry for entry in entries if not entry["prerelease"]]
    if stable:
        published_latest = json.loads(gh("api", f"repos/{repo}/releases/latest"))["tag_name"]
        latest = published_latest if any(entry["version"] == published_latest for entry in stable) else stable[0]["version"]
    (root / "data" / "downunder-releases.json").write_text(json.dumps({"latest": latest, "releases": entries}) + "\n")


if __name__ == "__main__":
    main()
