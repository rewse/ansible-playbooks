#!/usr/bin/env python3
"""Contract tests for time synchronization on the Raspberry Pi hosts."""

import pathlib
import unittest

import yaml

ROLE = pathlib.Path(__file__).resolve().parents[1] / "roles" / "raspberrypi"
VARS = ROLE / "vars" / "main.yml"
TEMPLATE = ROLE / "templates" / "ntp.sources.j2"
NTP = ROLE / "tasks" / "ntp.yml"
HANDLERS = ROLE / "handlers" / "main.yml"
CHECK_GUARD = "not (ansible_check_mode and __raspberrypi_chrony is changed)"


class NtpTest(unittest.TestCase):
    def test_role_keeps_ubuntu_sources(self):
        data = yaml.safe_load(VARS.read_text())
        self.assertNotIn("raspberrypi_ntp_servers", data)
        self.assertFalse(TEMPLATE.exists())

    def test_tasks(self):
        tasks = {task["name"]: task for task in yaml.safe_load(NTP.read_text())}
        self.assertEqual(
            list(tasks),
            [
                "ntp | Install Chrony",
                "ntp | Start Chrony",
                "ntp | Remove legacy NTP servers",
            ],
        )
        install = tasks["ntp | Install Chrony"]
        self.assertEqual(install["ansible.builtin.apt"]["name"], "chrony")
        self.assertEqual(install["register"], "__raspberrypi_chrony")
        start = tasks["ntp | Start Chrony"]
        self.assertEqual(
            (
                start["ansible.builtin.systemd"]["name"],
                start["ansible.builtin.systemd"]["enabled"],
                start["ansible.builtin.systemd"]["state"],
            ),
            ("chrony", True, "started"),
        )
        self.assertEqual(start["when"], CHECK_GUARD)
        remove = tasks["ntp | Remove legacy NTP servers"]
        self.assertEqual(
            remove["ansible.builtin.file"],
            {"path": "/etc/chrony/sources.d/ntp.sources", "state": "absent"},
        )
        self.assertEqual(remove["notify"], "Restart chrony")

    def test_handlers(self):
        names = [handler["name"] for handler in yaml.safe_load(HANDLERS.read_text())]
        self.assertIn("Restart chrony", names)
        self.assertNotIn("Restart systemd-timesyncd", names)


if __name__ == "__main__":
    unittest.main()
