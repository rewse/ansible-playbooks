#!/usr/bin/env python3
"""Contract tests for the PHP settings the httpd role installs."""

import pathlib
import unittest

import jinja2
import yaml

HTTPD = pathlib.Path(__file__).resolve().parents[1] / "roles" / "httpd"
VARS = HTTPD / "vars" / "ubuntu.yml"
INI = HTTPD / "files" / "pcre-jit.ini"
PHP = HTTPD / "tasks" / "php.yml"


class PhpTest(unittest.TestCase):
    def test_php_version_follows_the_release(self):
        data = yaml.safe_load(VARS.read_text())
        self.assertEqual(
            data["httpd_php_versions"], {"noble": "8.3", "resolute": "8.5"}
        )
        env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        expr = data["httpd_php_version"]
        for release, version in (("noble", "8.3"), ("resolute", "8.5")):
            rendered = env.from_string(expr).render(
                httpd_php_versions=data["httpd_php_versions"],
                ansible_facts={"distribution_release": release},
            )
            self.assertEqual(rendered, version)
        with self.assertRaises(jinja2.UndefinedError):
            env.from_string(expr).render(
                httpd_php_versions=data["httpd_php_versions"],
                ansible_facts={"distribution_release": "questing"},
            )

    def test_pcre_jit_is_disabled(self):
        lines = [
            line
            for line in INI.read_text().splitlines()
            if line and not line.startswith(";")
        ]
        self.assertEqual(lines, ["pcre.jit=0"])

    def test_pcre_jit_module_is_enabled(self):
        tasks = {task["name"]: task for task in yaml.safe_load(PHP.read_text())}
        copy = tasks["php | Copy PCRE JIT config"]
        self.assertEqual(copy["ansible.builtin.copy"]["src"], "pcre-jit.ini")
        self.assertEqual(
            copy["ansible.builtin.copy"]["dest"],
            "/etc/php/{{ httpd_php_version }}/mods-available",
        )
        self.assertEqual(copy["notify"], "Restart Apache")
        self.assertEqual(
            tasks["php | Enable PCRE JIT module"]["ansible.builtin.command"],
            "phpenmod -v {{ httpd_php_version }} -s ALL pcre-jit",
        )


if __name__ == "__main__":
    unittest.main()
