#!/usr/bin/env python3
"""Contract tests for the leaf role."""

import pathlib
import unittest

import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
ROLE = REPO_ROOT / "roles" / "leaf"
ARCHIVE_NAME = (
    "leaf-{{ __leaf_release.version }}-{{ ansible_facts['architecture'] }}"
    "-unknown-linux-gnu.tar.gz"
)
ARCHIVE = "/usr/local/src/" + ARCHIVE_NAME


def load(file: str) -> list[dict]:
    return yaml.safe_load((ROLE / "tasks" / file).read_text())


def task(file: str, name: str) -> dict:
    return next(t for t in load(file) if t["name"] == name)


def role_vars() -> dict:
    return yaml.safe_load((ROLE / "vars" / "main.yml").read_text())


class MainTest(unittest.TestCase):
    def test_linux_is_imported_with_update_tag(self):
        entry = task("main.yml", "Import linux tasks")
        self.assertEqual(entry["ansible.builtin.import_tasks"], "linux.yml")
        self.assertEqual(entry["when"], "ansible_facts['system'] == \"Linux\"")
        self.assertEqual(entry["tags"], ["leaf_linux", "update"])


class LinuxTest(unittest.TestCase):
    def test_installs_alsa(self):
        apt = task("linux.yml", "linux | Install ALSA library")["ansible.builtin.apt"]
        self.assertEqual(apt["name"], "libasound2t64")

    def test_resolves_aged_release_for_this_architecture(self):
        value = task("linux.yml", "linux | Resolve aged release")[
            "ansible.builtin.set_fact"
        ]["__leaf_release"]
        self.assertIn("'github-release:DeepanshuMishraa/leaf'", value)
        self.assertIn(
            "asset='leaf-' ~ ansible_facts['architecture']"
            " ~ '-unknown-linux-gnu.tar.gz'",
            value,
        )

    def test_download_is_pinned_by_sha256(self):
        get_url = task("linux.yml", "linux | Download archive")[
            "ansible.builtin.get_url"
        ]
        self.assertEqual(get_url["checksum"], "{{ __leaf_release.checksum }}")
        self.assertEqual(get_url["dest"], ARCHIVE)

    def test_extracts_only_the_binary(self):
        t = task("linux.yml", "linux | Extract binary")
        unarchive = t["ansible.builtin.unarchive"]
        self.assertEqual(
            (
                unarchive["src"],
                unarchive["dest"],
                unarchive["include"],
                unarchive["mode"],
            ),
            (ARCHIVE, "/usr/local/bin", ["leaf"], "0755"),
        )
        self.assertTrue(unarchive["remote_src"])
        self.assertEqual(t["when"], "not ansible_check_mode")

    def test_removes_older_archives(self):
        find = task("linux.yml", "linux | Find older archives")["ansible.builtin.find"]
        self.assertEqual(find["patterns"], "leaf-*-unknown-linux-gnu.tar.gz")
        self.assertEqual(find["excludes"], ARCHIVE_NAME)


if __name__ == "__main__":
    unittest.main()
