#!/usr/bin/env python3
"""Contract tests for the desktop role's network component."""

import pathlib
import unittest

import yaml

TASKS = pathlib.Path(__file__).resolve().parents[1] / "roles" / "desktop" / "tasks"


def load(name):
    return yaml.safe_load((TASKS / name).read_text())


class DesktopNetworkTest(unittest.TestCase):
    def test_main_imports_the_network_component(self):
        imports = {
            task["ansible.builtin.import_tasks"]: task for task in load("main.yml")
        }
        self.assertEqual(imports["network.yml"]["tags"], ["desktop_network"])

    def test_networkd_wait_online_is_disabled(self):
        tasks = {task["name"]: task for task in load("network.yml")}
        task = tasks["network | Disable systemd-networkd-wait-online"]
        self.assertEqual(
            task["ansible.builtin.systemd_service"],
            {"name": "systemd-networkd-wait-online.service", "enabled": False},
        )


if __name__ == "__main__":
    unittest.main()
