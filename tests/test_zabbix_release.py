#!/usr/bin/env python3
"""Contract tests for the zabbix-release package the Zabbix roles install."""

import pathlib
import unittest

import yaml

REPO = pathlib.Path(__file__).resolve().parents[1]
ROLES = ("zabbix_agent", "zabbix_bridge_adapter", "zabbix_server")


class ZabbixReleaseTest(unittest.TestCase):
    def test_release_package_takes_new_sources(self):
        for role in ROLES:
            with self.subTest(role=role):
                path = REPO / "roles" / role / "tasks" / "package.yml"
                task = next(
                    task
                    for task in yaml.safe_load(path.read_text())
                    if task["name"] == "package | Install zabbix-release package"
                )
                self.assertEqual(
                    task["ansible.builtin.apt"]["dpkg_options"],
                    "force-confnew,force-confdef",
                )


if __name__ == "__main__":
    unittest.main()
