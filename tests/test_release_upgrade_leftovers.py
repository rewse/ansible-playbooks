#!/usr/bin/env python3
"""Contract tests for state that a release upgrade leaves behind."""

import pathlib
import unittest

import yaml

ROLES = pathlib.Path(__file__).resolve().parents[1] / "roles"
PYTHON_MINOR = (
    "{{ ansible_facts['python']['version']['major'] }}"
    ".{{ ansible_facts['python']['version']['minor'] }}"
)
VENVS = (
    (
        "mhz19",
        "publisher.yml",
        "publisher",
        "uv venv --clear --python /usr/bin/python3 /opt/mhz19",
        "/opt/mhz19",
    ),
    (
        "sslcert",
        "certbot.yml",
        "certbot",
        "uv venv --clear --python /usr/bin/python3 /opt/certbot",
        "/opt/certbot",
    ),
    (
        "zabbix_mcp",
        "app.yml",
        "app",
        "uv venv --clear --python /usr/bin/python3 /opt/zabbix-mcp/venv",
        "/opt/zabbix-mcp/venv",
    ),
)


def task(role, file, name):
    tasks = yaml.safe_load((ROLES / role / "tasks" / file).read_text())
    return next(task for task in tasks if task["name"] == name)


class VenvTest(unittest.TestCase):
    def test_venv_is_rebuilt_for_a_new_python(self):
        for role, file, component, command, path in VENVS:
            with self.subTest(role=role):
                found = task(role, file, f"{component} | Create virtual environment")
                cmd = found["ansible.builtin.command"]
                if isinstance(cmd, dict):
                    args = cmd
                    cmd = cmd["cmd"]
                else:
                    args = found["args"]
                self.assertEqual(cmd, command)
                self.assertEqual(args["creates"], f"{path}/lib/python{PYTHON_MINOR}")
                self.assertEqual(
                    found["environment"], "{{ supply_chain_cooldown_environment }}"
                )


class Mhz19BuildTest(unittest.TestCase):
    def test_lgpio_can_build_from_source(self):
        # lgpio publishes wheels only up to CPython 3.12, so a newer system
        # Python builds it from its sdist, which needs SWIG and liblgpio.
        tasks = yaml.safe_load(
            (ROLES / "mhz19" / "tasks" / "publisher.yml").read_text()
        )
        names = [task["name"] for task in tasks]
        build = task("mhz19", "publisher.yml", "publisher | Install build packages")
        self.assertEqual(
            build["ansible.builtin.apt"]["name"],
            ["build-essential", "liblgpio-dev", "python3-dev", "swig"],
        )
        # A failed APT run must leave the existing venv in place.
        self.assertLess(
            names.index("publisher | Install build packages"),
            names.index("publisher | Create virtual environment"),
        )


class CertbotBuildTest(unittest.TestCase):
    def test_python_augeas_can_build_from_source(self):
        # python-augeas, which certbot-apache needs, ships only an sdist.
        tasks = yaml.safe_load(
            (ROLES / "sslcert" / "tasks" / "certbot.yml").read_text()
        )
        names = [task["name"] for task in tasks]
        packages = task(
            "sslcert", "certbot.yml", "certbot | Install prerequisite packages"
        )
        self.assertEqual(
            packages["ansible.builtin.apt"]["name"],
            ["build-essential", "libaugeas-dev", "python3", "python3-dev"],
        )
        self.assertLess(
            names.index("certbot | Install prerequisite packages"),
            names.index("certbot | Create virtual environment"),
        )


class GhosttyTest(unittest.TestCase):
    def test_link_skips_a_packaged_entry(self):
        tasks = yaml.safe_load((ROLES / "ubuntu" / "tasks" / "ghostty.yml").read_text())
        names = [task["name"] for task in tasks]
        check = task(
            "ubuntu", "ghostty.yml", "ghostty | Check the packaged terminfo name"
        )
        self.assertEqual(
            check["ansible.builtin.stat"]["path"], "/usr/share/terminfo/g/ghostty"
        )
        self.assertEqual(check["register"], "__ubuntu_ghostty_name")
        link = task("ubuntu", "ghostty.yml", "ghostty | Link terminfo name")
        self.assertEqual(
            link["when"], "not (__ubuntu_ghostty_name.stat.isreg | default(false))"
        )
        self.assertLess(
            names.index("ghostty | Check the packaged terminfo name"),
            names.index("ghostty | Link terminfo name"),
        )


if __name__ == "__main__":
    unittest.main()
