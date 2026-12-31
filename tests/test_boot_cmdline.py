#!/usr/bin/env python3
"""Behaviour tests for the kernel command lines the Raspberry Pi roles edit.

Ubuntu 26.04 moves cmdline.txt from the root of the boot partition into
current/ (and new/ while untested assets wait for tryboot), so the tasks find
the files and edit whichever the layout holds.
"""

import ast
import pathlib
import unittest

import jinja2
import yaml

ROLES = pathlib.Path(__file__).resolve().parents[1] / "roles"
CASES = (
    (
        "raspberrypi",
        "nvme.yml",
        "nvme",
        "__raspberrypi_cmdlines",
        "nvme | Disable power saving on the kernel command line",
    ),
    (
        "mhz19",
        "serial.yml",
        "serial",
        "__mhz19_cmdlines",
        "serial | Remove the serial console from the kernel command line",
    ),
)
ROOT = "/boot/firmware/cmdline.txt"
CURRENT = "/boot/firmware/current/cmdline.txt"
NEW = "/boot/firmware/new/cmdline.txt"
OLD = "/boot/firmware/old/cmdline.txt"


def tasks(role, file):
    return yaml.safe_load((ROLES / role / "tasks" / file).read_text())


def named(role, file, name):
    return next(task for task in tasks(role, file) if task["name"] == name)


class BootCmdlineTest(unittest.TestCase):
    def targets(self, found):
        """Return, per role, the files the lineinfile loop edits."""
        results = set()
        for role, file, component, register, edit in CASES:
            expr = named(role, file, edit)["loop"]
            rendered = (
                jinja2.Environment(undefined=jinja2.StrictUndefined)
                .from_string(expr)
                .render(**{register: {"files": [{"path": path} for path in found]}})
            )
            results.add(tuple(sorted(ast.literal_eval(rendered))))
        self.assertEqual(len(results), 1, "the roles disagree")
        return list(results.pop())

    def test_find_covers_the_boot_partition(self):
        for role, file, component, register, edit in CASES:
            with self.subTest(role=role):
                names = [task["name"] for task in tasks(role, file)]
                find_name = f"{component} | Find the kernel command lines"
                self.assertLess(names.index(find_name), names.index(edit))
                find = named(role, file, find_name)
                self.assertEqual(
                    find["ansible.builtin.find"],
                    {
                        "paths": "/boot/firmware",
                        "patterns": "cmdline.txt",
                        "recurse": True,
                        "depth": 2,
                    },
                )
                self.assertEqual(find["register"], register)

    def test_classic_layout_edits_the_root_file(self):
        self.assertEqual(self.targets([ROOT]), [ROOT])

    def test_stable_layout_edits_current_only(self):
        self.assertEqual(self.targets([CURRENT, OLD]), [CURRENT])

    def test_untested_layout_edits_current_and_new(self):
        self.assertEqual(self.targets([CURRENT, NEW, OLD]), [CURRENT, NEW])

    def test_lineinfile_uses_the_loop_item(self):
        for role, file, _, _, edit in CASES:
            with self.subTest(role=role):
                self.assertEqual(
                    named(role, file, edit)["ansible.builtin.lineinfile"]["path"],
                    "{{ item }}",
                )


if __name__ == "__main__":
    unittest.main()
