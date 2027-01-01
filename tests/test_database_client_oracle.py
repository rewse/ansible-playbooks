#!/usr/bin/env python3
"""Contract tests for the Oracle Instant Client the database_client role installs."""

import pathlib
import unittest

import yaml

ORACLE = (
    pathlib.Path(__file__).resolve().parents[1]
    / "roles"
    / "database_client"
    / "tasks"
    / "oracle.yml"
)
LIBDIR = "/usr/lib/{{ ansible_facts['architecture'] }}-linux-gnu"


def tasks():
    return yaml.safe_load(ORACLE.read_text())


def by_name():
    return {task["name"]: task for task in tasks()}


class OracleLibaioTest(unittest.TestCase):
    def test_libaio_is_installed_first(self):
        first = tasks()[0]
        self.assertEqual(first["name"], "oracle | Install libaio")
        self.assertEqual(
            first["ansible.builtin.apt"], {"name": "libaio1t64", "state": "present"}
        )
        self.assertEqual(first["register"], "__database_client_oracle_libaio")

    def test_link_is_skipped_only_when_a_dry_run_predicts_the_install(self):
        link = by_name()["oracle | Link libaio.so.1"]
        self.assertEqual(
            link["when"],
            "not (ansible_check_mode and __database_client_oracle_libaio is changed)",
        )

    def test_libaio_is_linked_under_the_name_instant_client_loads(self):
        link = by_name()["oracle | Link libaio.so.1"]
        self.assertEqual(
            link["ansible.builtin.file"],
            {
                "src": f"{LIBDIR}/libaio.so.1t64",
                "dest": f"{LIBDIR}/libaio.so.1",
                "state": "link",
            },
        )


if __name__ == "__main__":
    unittest.main()
