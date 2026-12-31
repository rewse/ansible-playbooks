#!/usr/bin/env python3
"""Contract tests for the udev rule that unlocks and mounts the NAS volumes."""

import codecs
import pathlib
import re
import unittest

import jinja2

TEMPLATE = (
    pathlib.Path(__file__).resolve().parents[1]
    / "roles"
    / "nas"
    / "templates"
    / "99-nas-hotplug.rules.j2"
)
VOLUME = {"name": "nas-data", "path": "/srv/nas/data", "luks_uuid": "uuid-1"}


def render():
    env = jinja2.Environment(keep_trailing_newline=True)
    env.filters["comment"] = lambda text: "# " + text
    env.filters["regex_replace"] = lambda text, pattern, repl: re.sub(
        pattern, repl, text
    )
    return env.from_string(TEMPLATE.read_text()).render(
        ansible_managed="Ansible managed", nas_volumes=[VOLUME]
    )


def wanted(line):
    """Return the unit a rule asks for, decoded the way udev decodes e"..."."""
    match = re.search(r'ENV\{SYSTEMD_WANTS\}\+=e"([^"]*)"', line)
    if match is None:
        raise AssertionError(f"no e-string SYSTEMD_WANTS in {line!r}")
    return codecs.decode(match.group(1), "unicode_escape")


class HotplugRuleTest(unittest.TestCase):
    def rule(self, needle):
        return next(line for line in render().splitlines() if needle in line)

    def test_unlock_names_the_crypttab_unit(self):
        # systemd-escape spells the instance nas\x2ddata. udev 259 passes a
        # plain string through unchanged, and only an e-string decodes \\ to \
        # on every release, so the rule must use one.
        line = self.rule('ENV{ID_FS_UUID}=="uuid-1"')
        self.assertEqual(wanted(line), "systemd-cryptsetup@nas\\x2ddata.service")

    def test_mount_names_the_mount_unit(self):
        line = self.rule('ENV{DM_NAME}=="nas-data"')
        self.assertEqual(wanted(line), "srv-nas-data.mount")


if __name__ == "__main__":
    unittest.main()
