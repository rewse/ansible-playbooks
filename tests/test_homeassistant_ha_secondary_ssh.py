#!/usr/bin/env python3
"""Contract tests for the secondary's SSH access to the primary."""

import pathlib
import re
import unittest

import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
ROLE = REPO_ROOT / "roles" / "homeassistant_ha_secondary"
KEY = "/root/.ssh/id_rsa_primary"
# Matches an ssh command line (`ssh \` continued, or `-e "ssh ...`), not ssh_primary.
SSH_CALL = re.compile(r'(\bssh \\\n(?:.*\\\n)*.*|"ssh [^"]*")')
EXPECTED_CALLS = {
    "homeassistant-failback.j2": 3,
    "homeassistant-failover.j2": 1,
    "homeassistant-sync.j2": 1,
    "sslcert-sync.j2": 1,
}


class PrimarySshTest(unittest.TestCase):
    def test_key_path_is_a_role_constant(self):
        values = yaml.safe_load((ROLE / "vars" / "main.yml").read_text())
        self.assertEqual(values["homeassistant_ha_secondary_primary_ssh_key"], KEY)

    def test_key_is_generated_as_rsa_4096_on_the_secondary(self):
        tasks = yaml.safe_load((ROLE / "tasks" / "sshkey.yml").read_text())
        (task,) = [t for t in tasks if "community.crypto.openssh_keypair" in t]
        args = task["community.crypto.openssh_keypair"]
        self.assertEqual(
            args["path"], "{{ homeassistant_ha_secondary_primary_ssh_key }}"
        )
        self.assertEqual(args["type"], "rsa")
        self.assertEqual(args["size"], 4096)
        self.assertEqual(args["mode"], "0600")

    def test_sshkey_is_imported_first(self):
        main = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
        self.assertEqual(main[0]["ansible.builtin.import_tasks"], "sshkey.yml")
        self.assertEqual(main[0]["tags"], ["homeassistant_ha_secondary_sshkey"])

    # Without -i the scripts fall back to the personal key, which the hosts no
    # longer hold; over IPv6 the primary's from= restriction refuses them.
    def test_every_ssh_call_uses_the_primary_key(self):
        for name, count in EXPECTED_CALLS.items():
            calls = SSH_CALL.findall((ROLE / "templates" / name).read_text())
            with self.subTest(template=name):
                self.assertEqual(len(calls), count)
                for call in calls:
                    self.assertIn(
                        "-i [% homeassistant_ha_secondary_primary_ssh_key %]", call
                    )
                    self.assertIn("-o IdentitiesOnly=yes", call)
                    self.assertIn("-o AddressFamily=inet", call)

    def test_primary_accepts_only_the_rsa_key(self):
        keys = yaml.safe_load(
            (
                REPO_ROOT / "inventory" / "host_vars" / "fox.rewse.jp" / "ubuntu.yml"
            ).read_text()
        )["ubuntu_admin_extra_authorized_keys"]
        (entry,) = [k for k in keys if k.endswith(" root@hotel")]
        self.assertTrue(entry.startswith('from="192.168.0.40",restrict ssh-rsa '))


if __name__ == "__main__":
    unittest.main()
