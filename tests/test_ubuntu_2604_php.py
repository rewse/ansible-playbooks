#!/usr/bin/env python3
"""Contract tests for the PHP and boot packages Ubuntu 26.04 needs."""

import pathlib
import unittest

import yaml

ROLES = pathlib.Path(__file__).resolve().parents[1] / "roles"


def tasks(role, file):
    return {
        t["name"]: t
        for t in yaml.safe_load((ROLES / role / "tasks" / file).read_text())
    }


class ZabbixFpmTest(unittest.TestCase):
    def test_proxy_fcgi_is_enabled(self):
        # zabbix-apache-conf hands PHP to php-fpm through proxy_fcgi from
        # Ubuntu 26.04; without the module Apache serves the scripts as text.
        task = tasks("zabbix_server", "frontend.yml")["frontend | Enable proxy_fcgi"]
        self.assertEqual(
            task["community.general.apache2_module"], {"name": "proxy_fcgi"}
        )
        self.assertEqual(task["notify"], "Restart Apache")


class HttpdPhpModuleTest(unittest.TestCase):
    def test_release_php_module_is_enabled(self):
        task = tasks("httpd", "package.yml")["package | Enable the PHP module"]
        self.assertEqual(
            task["community.general.apache2_module"],
            {"name": "php{{ httpd_php_version }}"},
        )
        self.assertEqual(task["notify"], "Restart Apache")

    def test_other_release_php_modules_are_disabled(self):
        # A release upgrade removes the old libapache2-mod-php but leaves its
        # mods-enabled links, and Apache then fails to load the missing module.
        task = tasks("httpd", "package.yml")[
            "package | Disable PHP modules of other releases"
        ]
        self.assertEqual(
            task["ansible.builtin.file"],
            {
                "path": "/etc/apache2/mods-enabled/php{{ item.0 }}.{{ item.1 }}",
                "state": "absent",
            },
        )
        self.assertEqual(
            task["loop"],
            "{{ httpd_php_versions.values() | reject('equalto', httpd_php_version)"
            " | product(['conf', 'load']) | list }}",
        )
        self.assertEqual(task["notify"], "Restart Apache")

    def test_stale_links_go_before_any_module_task(self):
        # apache2_module runs apache2ctl -M first, which fails while a link
        # still names a module whose library is gone.
        names = list(tasks("httpd", "package.yml"))
        cleanup = names.index("package | Disable PHP modules of other releases")
        self.assertLess(cleanup, names.index("package | Enable the PHP module"))
        self.assertLess(cleanup, names.index("package | Enable Apache modules"))

    def test_module_tasks_skip_a_dry_run_that_would_clear_links(self):
        # Check mode leaves the stale links in place, so apache2ctl -M would
        # still fail inside the module tasks.
        all_tasks = tasks("httpd", "package.yml")
        cleanup = all_tasks["package | Disable PHP modules of other releases"]
        self.assertEqual(cleanup["register"], "__httpd_php_stale_links")
        guard = "not (ansible_check_mode and __httpd_php_stale_links is changed)"
        for name in (
            "package | Enable the PHP module",
            "package | Enable Apache modules",
        ):
            with self.subTest(task=name):
                self.assertEqual(all_tasks[name]["when"], guard)

    def test_mod_php_is_installed_explicitly(self):
        # php-fpm also satisfies the php package's dependency on Ubuntu 26.04.
        names = tasks("httpd", "package.yml")["package | Install packages"][
            "ansible.builtin.apt"
        ]["name"]
        self.assertIn("libapache2-mod-php{{ httpd_php_version }}", names)


class PibootTest(unittest.TestCase):
    def test_piboot_try_is_installed_where_it_exists(self):
        # The release upgrader installs piboot-try only when ubuntu-server-raspi
        # is present, and flash-kernel alone cannot write a Pi 5's boot assets.
        # Ubuntu publishes piboot-try from 26.04 only.
        all_tasks = tasks("raspberrypi", "package.yml")
        self.assertNotIn(
            "piboot-try",
            all_tasks["package | Install packages"]["ansible.builtin.apt"]["name"],
        )
        task = all_tasks["package | Install the A/B boot tool"]
        self.assertEqual(task["ansible.builtin.apt"], {"name": "piboot-try"})
        self.assertEqual(
            task["when"], "ansible_facts['distribution_major_version'] | int >= 26"
        )


if __name__ == "__main__":
    unittest.main()
