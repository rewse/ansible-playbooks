#!/usr/bin/env python3
"""Contract tests for the MySQL repository the database_client role sets up."""

import pathlib
import re
import unittest

import yaml

MYSQL = (
    pathlib.Path(__file__).resolve().parents[1]
    / "roles"
    / "database_client"
    / "tasks"
    / "mysql.yml"
)
LIST_PATTERN = (
    "(?m)^deb .* ' ~ ansible_facts['distribution_release'] ~ ' mysql-apt-config$"
)
REPAIRING = (
    "__database_client_mysql_release is changed or __database_client_mysql_list_stale"
)
SIGNED = "deb [signed-by=/usr/share/keyrings/mysql-apt-config.gpg]"


def tasks():
    return {task["name"]: task for task in yaml.safe_load(MYSQL.read_text())}


def list_is_current(content, release):
    """Apply the role's pattern the way Ansible's search test does."""
    pattern = LIST_PATTERN.replace(
        "' ~ ansible_facts['distribution_release'] ~ '", release
    )
    return re.search(pattern, content) is not None


class MysqlRepositoryTest(unittest.TestCase):
    def test_codename_follows_the_release(self):
        debconf = tasks()["mysql | Set the repository codename"]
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

    def test_repository_package_is_registered(self):
        self.assertEqual(
            tasks()["mysql | Add apt repository"]["register"],
            "__database_client_mysql_release",
        )

    def test_list_is_read_unless_a_dry_run_adds_the_package(self):
        read = tasks()["mysql | Read the repository list"]
        self.assertEqual(
            read["ansible.builtin.slurp"]["src"], "/etc/apt/sources.list.d/mysql.list"
        )
        self.assertEqual(read["register"], "__database_client_mysql_list")
        self.assertEqual(
            read["when"],
            "not (ansible_check_mode and __database_client_mysql_release is changed)",
        )

    def test_stale_list_is_detected(self):
        fact = tasks()["mysql | Check the repository list"]["ansible.builtin.set_fact"]
        expr = fact["__database_client_mysql_list_stale"]
        self.assertIn("__database_client_mysql_codename is changed", expr)
        self.assertIn(
            "__database_client_mysql_list.content | default('') | b64decode", expr
        )
        self.assertIn(f"is not search('{LIST_PATTERN}')", expr)

    def test_pattern_accepts_only_an_active_line_for_the_release(self):
        noble = f"{SIGNED} http://repo.mysql.com/apt/ubuntu/ noble mysql-apt-config\n"
        resolute = noble.replace(" noble ", " resolute ")
        disabled = f"# {resolute.rstrip()} # disabled on upgrade to resolute\n"
        self.assertTrue(list_is_current(noble, "noble"))
        self.assertTrue(list_is_current(resolute, "resolute"))
        self.assertFalse(list_is_current(noble, "resolute"))
        self.assertFalse(list_is_current(disabled, "resolute"))
        self.assertFalse(list_is_current("", "resolute"))

    def test_list_is_rewritten_when_stale(self):
        rewrite = tasks()["mysql | Rewrite the repository list"]
        self.assertEqual(
            rewrite["ansible.builtin.command"],
            "dpkg-reconfigure -f noninteractive mysql-apt-config",
        )
        self.assertEqual(rewrite["when"], "__database_client_mysql_list_stale")
        # Without the variable the package's config script takes its menu path
        # and never returns, even with -f noninteractive.
        self.assertEqual(rewrite["environment"], {"DEBIAN_FRONTEND": "noninteractive"})
        self.assertIs(rewrite["changed_when"], True)

    def test_installs_follow_a_repaired_repository(self):
        all_tasks = tasks()
        self.assertEqual(
            all_tasks["mysql | Install client packages"]["ansible.builtin.apt"][
                "update_cache"
            ],
            "{{ " + REPAIRING + " }}",
        )
        # Connector/J comes only from Oracle's repository, which a dry run can
        # neither add nor repair.
        self.assertEqual(
            all_tasks["mysql | Install Connector/J"]["when"],
            f"not (ansible_check_mode and ({REPAIRING}))",
        )

    def test_order(self):
        names = list(tasks())
        self.assertEqual(
            names,
            [
                "mysql | Add apt repository",
                "mysql | Set the repository codename",
                "mysql | Read the repository list",
                "mysql | Check the repository list",
                "mysql | Rewrite the repository list",
                "mysql | Install client packages",
                "mysql | Install Connector/J",
            ],
        )


if __name__ == "__main__":
    unittest.main()
