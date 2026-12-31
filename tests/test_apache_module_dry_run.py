#!/usr/bin/env python3
"""Contract tests for enabling Apache modules in check mode."""

import pathlib
import unittest

import yaml

ROLES = pathlib.Path(__file__).resolve().parents[1] / "roles"
# httpd's package component clears stale PHP module links and skips its own
# module tasks in a dry run that would clear them, so it is not listed here.
EXEMPT = {("httpd", "package.yml")}


def module_tasks():
    for path in sorted(ROLES.glob("*/tasks/*.yml")):
        key = (path.parts[-3], path.name)
        if key in EXEMPT:
            continue
        for task in yaml.safe_load(path.read_text()) or []:
            if "community.general.apache2_module" in task:
                yield key, task


class ApacheModuleDryRunTest(unittest.TestCase):
    def test_module_tasks_exist(self):
        self.assertGreaterEqual(len(list(module_tasks())), 7)

    def test_config_check_is_ignored_only_in_check_mode(self):
        # apache2_module runs apache2ctl -M first. Right after a release upgrade
        # a link to the removed PHP module makes that fail, and a dry run does not
        # clear the link, so the check would fail before httpd's apply fixes it.
        for (role, file), task in module_tasks():
            with self.subTest(role=role, file=file, task=task["name"]):
                self.assertEqual(
                    task["community.general.apache2_module"].get("ignore_configcheck"),
                    "{{ ansible_check_mode }}",
                )


if __name__ == "__main__":
    unittest.main()
