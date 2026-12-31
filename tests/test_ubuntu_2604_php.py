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


class PibootTest(unittest.TestCase):
    def test_piboot_try_is_installed(self):
        # The release upgrader installs piboot-try only when ubuntu-server-raspi
        # is present, and flash-kernel alone cannot write a Pi 5's boot assets.
        names = tasks("raspberrypi", "package.yml")["package | Install packages"][
            "ansible.builtin.apt"
        ]["name"]
        self.assertIn("piboot-try", names)
        self.assertEqual(names, sorted(names))


if __name__ == "__main__":
    unittest.main()
