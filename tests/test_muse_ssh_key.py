#!/usr/bin/env python3
"""Contract tests for the key Muse signs in with."""

import pathlib
import unittest

import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
VARS = REPO_ROOT / "roles" / "muse" / "vars" / "main.yml"


class MuseSshKeyTest(unittest.TestCase):
    # 256-bit elliptic curves are flagged by the NSA's December 2026 advisory;
    # RSA is the stopgap until ML-DSA keys work on both ends.
    def test_muse_signs_in_with_an_rsa_key(self):
        key = yaml.safe_load(VARS.read_text())["muse_ssh_public_key"]
        fields = key.split()
        self.assertEqual(fields[0], "ssh-rsa")
        self.assertEqual(fields[-1], "hatch")
        self.assertEqual(len(fields), 3)


if __name__ == "__main__":
    unittest.main()
