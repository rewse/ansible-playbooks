#!/usr/bin/env python3
"""Contract tests for the SSH client host key algorithms on Ubuntu hosts."""

import pathlib
import unittest

import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
ROLE = REPO_ROOT / "roles" / "ubuntu"
CONFIG = ROLE / "files" / "host_key_algorithms.conf"


class HostKeyAlgorithmsTest(unittest.TestCase):
    # 256-bit elliptic curves are flagged by the NSA's December 2026 advisory,
    # so peers prove themselves with their RSA host keys.
    def test_client_accepts_only_rsa_host_keys(self):
        lines = [
            line
            for line in CONFIG.read_text().splitlines()
            if line and not line.startswith("#")
        ]
        self.assertEqual(lines, ["HostKeyAlgorithms rsa-sha2-512,rsa-sha2-256"])

    def test_config_goes_to_the_client_drop_in_directory(self):
        tasks = yaml.safe_load((ROLE / "tasks" / "ssh.yml").read_text())
        (copy,) = [
            t["ansible.builtin.copy"]
            for t in tasks
            if t.get("ansible.builtin.copy", {}).get("src")
            == "host_key_algorithms.conf"
        ]
        self.assertEqual(copy["dest"], "/etc/ssh/ssh_config.d")
        self.assertEqual(copy["mode"], "0644")


if __name__ == "__main__":
    unittest.main()
