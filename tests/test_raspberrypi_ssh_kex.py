#!/usr/bin/env python3
"""Contract tests for the SSH client key exchange on the Raspberry Pi hosts."""

import pathlib
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
KEX = REPO_ROOT / "roles" / "raspberrypi" / "files" / "kex_algorithms.conf"


class KexTest(unittest.TestCase):
    # OpenSSH 9.6 on Ubuntu 24.04 knows no ML-KEM hybrid and refuses a config
    # that names one, so sntrup761x25519 is the only post-quantum choice.
    def test_client_uses_only_the_post_quantum_hybrid(self):
        lines = [
            line
            for line in KEX.read_text().splitlines()
            if line and not line.startswith("#")
        ]
        self.assertEqual(lines, ["KexAlgorithms sntrup761x25519-sha512@openssh.com"])


if __name__ == "__main__":
    unittest.main()
