#!/usr/bin/env python3
"""Contract tests for time synchronization on the Raspberry Pi hosts."""

import pathlib
import unittest

import jinja2
import yaml

ROLE = pathlib.Path(__file__).resolve().parents[1] / "roles" / "raspberrypi"
VARS = ROLE / "vars" / "main.yml"
TEMPLATE = ROLE / "templates" / "ntp.sources.j2"
NTP = ROLE / "tasks" / "ntp.yml"
HANDLERS = ROLE / "handlers" / "main.yml"
SERVERS = ["ntp.jst.mfeed.ad.jp", "ntp.nict.jp"]
CHECK_GUARD = "not (ansible_check_mode and __raspberrypi_chrony is changed)"


class NtpTest(unittest.TestCase):
    def test_servers(self):
        data = yaml.safe_load(VARS.read_text())
        self.assertEqual(data["raspberrypi_ntp_servers"], SERVERS)

    def test_sources_file(self):
        env = jinja2.Environment(keep_trailing_newline=True)
        env.filters["comment"] = lambda text: "# " + text
        out = env.from_string(TEMPLATE.read_text()).render(
            ansible_managed="Ansible managed", raspberrypi_ntp_servers=SERVERS
        )
        self.assertTrue(out.startswith("# Ansible managed"))
        lines = [line for line in out.splitlines() if line and not line.startswith("#")]
        self.assertEqual(
            lines,
            [
                "server ntp.jst.mfeed.ad.jp iburst prefer",
                "server ntp.nict.jp iburst prefer",
            ],
        )

    def test_tasks(self):
        tasks = {task["name"]: task for task in yaml.safe_load(NTP.read_text())}
        self.assertEqual(
            list(tasks),
            [
                "ntp | Install Chrony",
                "ntp | Configure NTP servers",
                "ntp | Start Chrony",
            ],
        )
        install = tasks["ntp | Install Chrony"]
        self.assertEqual(install["ansible.builtin.apt"]["name"], "chrony")
        self.assertEqual(install["register"], "__raspberrypi_chrony")
        configure = tasks["ntp | Configure NTP servers"]
        self.assertEqual(
            configure["ansible.builtin.template"]["dest"],
            "/etc/chrony/sources.d/ntp.sources",
        )
        self.assertEqual(configure["notify"], "Restart chrony")
        start = tasks["ntp | Start Chrony"]["ansible.builtin.systemd"]
        self.assertEqual(
            (start["name"], start["enabled"], start["state"]),
            ("chrony", True, "started"),
        )
        for name in ("ntp | Configure NTP servers", "ntp | Start Chrony"):
            self.assertEqual(tasks[name]["when"], CHECK_GUARD)

    def test_handlers(self):
        names = [handler["name"] for handler in yaml.safe_load(HANDLERS.read_text())]
        self.assertIn("Restart chrony", names)
        self.assertNotIn("Restart systemd-timesyncd", names)


if __name__ == "__main__":
    unittest.main()
