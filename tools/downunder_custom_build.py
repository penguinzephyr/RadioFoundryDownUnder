#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors
"""Validate and build the experimental DM-32UV custom profile."""

import argparse
import json
import re
import shlex
import subprocess
import sys
from pathlib import Path

FEATURES = {
    "POCSAG": True, "PAGER_TRIGGER": True, "PAGER_TX": True, "P25_DISCOVERY": True,
    "WATERFALL": True, "ACARS": True, "SYSTEM_STATS": True, "SMARTSCAN": True,
    "P25_HOME_LAYOUTS": True, "YSF": False,
}
TAG = re.compile(r"v[0-9]+\.[0-9]+(?:\.[0-9]+)?(?:-dev\.?[1-9][0-9]*)?")


def validate(tag, features):
    if not isinstance(tag, str) or not TAG.fullmatch(tag):
        raise ValueError("Choose a Down Under release tag.")
    if (not isinstance(features, list) or len(features) > len(FEATURES) or
            any(not isinstance(name, str) or name not in FEATURES for name in features) or
            len(set(features)) != len(features)):
        raise ValueError("Invalid feature selection.")
    if "PAGER_TRIGGER" in features and "POCSAG" not in features:
        raise ValueError("POCSAG Trigger requires Pager RX.")
    return sorted(features)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    parser.add_argument("features", help="JSON list of enabled features from the allowlist")
    parser.add_argument("--run", default="", help="Trusted toolchain command prefix")
    args = parser.parse_args()
    selected = validate(args.tag, json.loads(args.features))
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    tagged = subprocess.check_output(["git", "rev-parse", f"refs/tags/{args.tag}^{{commit}}"], text=True).strip()
    if tagged != sha:
        raise ValueError("Source checkout does not match the selected tag.")

    prefix = shlex.split(args.run) + ["make", "BOARD=dm32", "RELEASE=", "BUILD=build/downunder-custom",
                                    "CONFIG_BENCH_DIAG=y", "CONFIG_DEBUGLINK=y", "CONFIG_LANG_ES=n"]
    flags = [f"CONFIG_{name}={'y' if name in selected else 'n'}" for name in FEATURES]
    config = subprocess.check_output(prefix + flags + ["print-config"], text=True)
    effective = dict(line.split("=", 1) for line in config.splitlines() if "=" in line)
    if effective.get("LANG_ES") != "n":
        raise ValueError("The selected release cannot disable Spanish display language.")
    for name in FEATURES:
        if effective.get(name) != ("y" if name in selected else "n"):
            raise ValueError(f"The selected release cannot build the requested {name} setting.")
    subprocess.run(prefix + flags + ["-j4", "all", "stack-check"], check=True)
    sys.path.insert(0, str(Path.cwd() / "tools/rfoundry"))
    from rfoundry import boards, manifest

    image = Path("build/downunder-custom/rfoundry_dm32.bin").read_bytes()
    dest = Path("build/downunder-custom-artifact")
    dest.mkdir(parents=True, exist_ok=True)
    filename = "rfoundry_dm32.bin"
    spec = manifest.generate(boards.get("dm32"), image, args.tag, sha,
                             features=",".join(selected), file_name=filename)
    manifest.verify(spec, image, "dm32")
    (dest / filename).write_bytes(image)
    (dest / "manifest.json").write_text(manifest.dumps(spec))


if __name__ == "__main__":
    main()
