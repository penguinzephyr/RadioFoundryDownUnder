# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from downunder_custom_build import FEATURES, validate


class CustomBuildTest(unittest.TestCase):
    def test_valid_release_and_features(self):
        self.assertEqual(validate("v0.5.11", ["YSF", "POCSAG", "PAGER_TRIGGER"]),
                         ["PAGER_TRIGGER", "POCSAG", "YSF"])
        self.assertEqual(validate("v0.5.12-dev2", []), [])
        self.assertEqual(validate("v0.5.12-dev.2", list(FEATURES)), sorted(FEATURES))

    def test_profile_leaves_platform_services_at_their_defaults(self):
        for name in ("LANG_ES", "SNMP", "NET_WEBCTL", "TFTP"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate("v0.5.11", [name])

    def test_rejects_refs_outside_release_tags(self):
        for ref in ("downunder", "HEAD", "refs/tags/v0.5.11", "v0.5.11\n", None):
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                validate(ref, [])

    def test_rejects_invalid_feature_payloads(self):
        for features in ("YSF", ["YSF", "YSF"], ["YSF=y"], ["PAGER_TRIGGER"], [None]):
            with self.subTest(features=features), self.assertRaises(ValueError):
                validate("v0.5.11", features)


if __name__ == "__main__":
    unittest.main()
