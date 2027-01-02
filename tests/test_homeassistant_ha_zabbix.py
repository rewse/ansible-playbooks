#!/usr/bin/env python3
"""Regression tests for the homeassistant_ha_secondary UserParameters."""

import os
import pathlib
import re
import subprocess
import tempfile
import unittest

CONF = (
    pathlib.Path(__file__).resolve().parents[1]
    / "roles"
    / "homeassistant_ha_secondary"
    / "files"
    / "homeassistant-ha.conf"
)

UNIT_KEYS = {
    "homeassistant.failover.active[*]": "homeassistant-failover",
    "homeassistant.sync.active[*]": "homeassistant-sync",
}


def user_parameter(key):
    """Return the shell command a UserParameter runs for key."""
    prefix = f"UserParameter={key},"
    for line in CONF.read_text().splitlines():
        if line.startswith(prefix):
            return line[len(prefix) :]
    raise AssertionError(f"{key} is not defined")


def expand(command, *params):
    """Substitute positional references the way the agent does.

    The agent replaces $1 to $9 with the key parameters wherever they appear,
    including inside quotes, and turns $$ followed by a digit into $.
    """

    def replace(match):
        if match.group(1):
            return "$" + match.group(2)
        index = int(match.group(2)) - 1
        return params[index] if index < len(params) else ""

    return re.sub(r"\$(\$?)([1-9])", replace, command)


def run_with_stub_systemctl(command):
    """Run command with a systemctl stub; return its stdout and each argument."""
    with tempfile.TemporaryDirectory() as bin_dir:
        log = pathlib.Path(bin_dir) / "args"
        stub = pathlib.Path(bin_dir) / "systemctl"
        stub.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" > '{log}'\necho active\n")
        stub.chmod(0o755)
        env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}
        stdout = subprocess.run(
            ["sh", "-c", command], capture_output=True, text=True, env=env, check=False
        ).stdout
        args = log.read_text().splitlines() if log.exists() else None
        return stdout, args


class UnitActiveTest(unittest.TestCase):
    def test_checks_each_known_unit(self):
        for key, unit in UNIT_KEYS.items():
            for suffix in ("service", "timer"):
                with self.subTest(key=key, suffix=suffix):
                    stdout, args = run_with_stub_systemctl(
                        expand(user_parameter(key), suffix)
                    )
                    self.assertEqual(args, ["is-active", f"{unit}.{suffix}"])
                    self.assertEqual(stdout.strip(), "active")

    def test_runs_nothing_for_another_parameter(self):
        for key in UNIT_KEYS:
            for param in ("timer --host=x", "socket", "", "timer*"):
                with self.subTest(key=key, param=param):
                    stdout, args = run_with_stub_systemctl(
                        expand(user_parameter(key), param)
                    )
                    self.assertIsNone(args)
                    self.assertEqual(stdout, "")


if __name__ == "__main__":
    unittest.main()
