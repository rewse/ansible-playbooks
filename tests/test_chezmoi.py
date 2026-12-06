#!/usr/bin/env python3
"""Contract tests for the chezmoi role's installer."""

import pathlib
import re
import unittest

import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
TASKS = REPO_ROOT / "roles" / "chezmoi" / "tasks" / "package.yml"


def task(name: str) -> dict:
    tasks = yaml.safe_load(TASKS.read_text())
    return next(t for t in tasks if t["name"] == name)


class ChezmoiInstallerTest(unittest.TestCase):
    def setUp(self):
        self.command = task("package | Install with the official script")[
            "ansible.builtin.shell"
        ]

    def test_installer_is_fetched_over_https_only(self):
        # A scheme-less URL makes curl's first request plain HTTP, so the
        # script that runs as root could be replaced in transit.
        self.assertIn("https://get.chezmoi.io", self.command)
        self.assertIn("--proto '=https'", self.command)
        self.assertIn("--tlsv1.2", self.command)

    def test_installer_still_targets_usr_local_bin(self):
        self.assertRegex(self.command, r"-- -b /usr/local/bin$")


class RoleFetchSchemeTest(unittest.TestCase):
    """Every curl or wget fetch in role tasks names its scheme."""

    def test_no_scheme_less_fetches(self):
        fetch = re.compile(r"\b(?:curl|wget)\b[^\n]*")
        url_arg = re.compile(r"(?<![\w/:.-])([a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/\S*)?)")
        for path in sorted((REPO_ROOT / "roles").glob("*/tasks/*.yml")):
            for line in fetch.findall(path.read_text()):
                for arg in line.split()[1:]:
                    arg = arg.strip("\"'()$")
                    if "://" in arg or arg.startswith(("-", "/", "{")):
                        continue
                    with self.subTest(path=path.name, arg=arg):
                        self.assertIsNone(url_arg.fullmatch(arg))


if __name__ == "__main__":
    unittest.main()
