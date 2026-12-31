#!/usr/bin/env python3
"""Contract tests for the MySQL repository the database_client role sets up."""

import pathlib
import unittest

import yaml

MYSQL = (
    pathlib.Path(__file__).resolve().parents[1]
    / "roles"
    / "database_client"
    / "tasks"
    / "mysql.yml"
)


class MysqlRepositoryTest(unittest.TestCase):
    def test_codename_follows_the_release(self):
        tasks = {task["name"]: task for task in yaml.safe_load(MYSQL.read_text())}
        names = list(tasks)
        debconf = tasks["mysql | Set the repository codename"]
        self.assertEqual(
            debconf["ansible.builtin.debconf"],
            {
                "name": "mysql-apt-config",
                "question": "mysql-apt-config/repo-codename",
                "value": "{{ ansible_facts['distribution_release'] }}",
                "vtype": "select",
            },
        )
        self.assertEqual(debconf["register"], "__database_client_mysql_codename")
        rewrite = tasks["mysql | Rewrite the repository list"]
        self.assertEqual(
            rewrite["ansible.builtin.command"],
            "dpkg-reconfigure -f noninteractive mysql-apt-config",
        )
        self.assertEqual(rewrite["when"], "__database_client_mysql_codename is changed")
        # Without the variable the package's config script takes its menu path
        # and never returns, even with -f noninteractive.
        self.assertEqual(rewrite["environment"], {"DEBIAN_FRONTEND": "noninteractive"})
        self.assertIs(rewrite["changed_when"], True)
        self.assertEqual(
            tasks["mysql | Install client packages"]["ansible.builtin.apt"][
                "update_cache"
            ],
            "{{ __database_client_mysql_codename is changed }}",
        )
        self.assertLess(
            names.index("mysql | Add apt repository"),
            names.index("mysql | Set the repository codename"),
        )
        self.assertLess(
            names.index("mysql | Rewrite the repository list"),
            names.index("mysql | Install client packages"),
        )


if __name__ == "__main__":
    unittest.main()
