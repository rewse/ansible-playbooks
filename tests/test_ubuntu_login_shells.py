#!/usr/bin/env python3
"""Contract tests for the login shells the ubuntu role sets."""

import pathlib
import unittest

import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
TASKS = REPO_ROOT / "roles" / "ubuntu" / "tasks" / "user.yml"


def task(name: str) -> dict:
    return next(t for t in yaml.safe_load(TASKS.read_text()) if t["name"] == name)


class LoginShellTest(unittest.TestCase):
    # ssh runs Match exec through the login shell and fails on a relative
    # path, and chezmoi maintains only zsh dotfiles.
    def test_root_logs_in_with_zsh_by_absolute_path(self):
        user = task("user | Set root shell")["ansible.builtin.user"]
        self.assertEqual(user["name"], "root")
        self.assertEqual(user["shell"], "/usr/bin/zsh")

    def test_admin_logs_in_with_zsh_by_absolute_path(self):
        user = task("user | Create admin user")["ansible.builtin.user"]
        self.assertEqual(user["shell"], "/usr/bin/zsh")


if __name__ == "__main__":
    unittest.main()
