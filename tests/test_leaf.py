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


class DarwinTest(unittest.TestCase):
    def test_darwin_is_imported_with_its_tag(self):
        entry = task("main.yml", "Import darwin tasks")
        self.assertEqual(entry["ansible.builtin.import_tasks"], "darwin.yml")
        self.assertEqual(entry["when"], "ansible_facts['system'] == \"Darwin\"")
        self.assertEqual(entry["tags"], ["leaf_darwin"])

    def test_formula_comes_from_the_vendor_tap(self):
        v = role_vars()
        self.assertEqual(
            (v["leaf_tap"], v["leaf_formula"]),
            ("deepanshumishraa/tap", "deepanshumishraa/tap/leaf"),
        )

    def test_formula_is_trusted_before_install(self):
        names = [t["name"] for t in load("darwin.yml")]
        self.assertLess(
            names.index("darwin | Trust formula"),
            names.index("darwin | Install formula"),
        )
        trust = task("darwin.yml", "darwin | Trust formula")
        self.assertEqual(
            trust["ansible.builtin.command"], "brew trust --formula {{ leaf_formula }}"
        )
        self.assertFalse(trust["changed_when"])

    def test_formula_install_skips_dry_run_before_tap_exists(self):
        names = [t["name"] for t in load("darwin.yml")]
        self.assertEqual(
            task("darwin.yml", "darwin | Add tap")["register"], "__leaf_tap"
        )
        t = task("darwin.yml", "darwin | Install formula")
        self.assertEqual(
            t["when"], "not (ansible_check_mode and __leaf_tap is changed)"
        )
        self.assertLess(
            names.index("darwin | Add tap"), names.index("darwin | Install formula")
        )

    def test_plugin_is_installed_through_the_homebrew_symlink(self):
        t = task("darwin.yml", "darwin | Install Rex plugin")
        self.assertEqual(
            t["ansible.builtin.command"], "/opt/homebrew/bin/leaf rex install"
        )
        self.assertEqual(t["environment"], {"LEAF_REX": "/opt/homebrew/bin/rex"})
        self.assertTrue(t["changed_when"])

    def test_plugin_install_runs_only_without_the_block(self):
        t = task("darwin.yml", "darwin | Install Rex plugin")
        self.assertEqual(
            t["when"],
            "not __leaf_rex_config.stat.exists or '-- >>> leaf >>>' not in"
            " (__leaf_rex_config_content.content | b64decode)",
        )

    def test_config_is_read_only_when_it_exists(self):
        t = task("darwin.yml", "darwin | Read Rex config")
        self.assertEqual(t["ansible.builtin.slurp"]["src"], "{{ leaf_rex_config }}")
        self.assertEqual(t["when"], "__leaf_rex_config.stat.exists")


class PlaybookTest(unittest.TestCase):
    PLAYBOOKS = (
        "cloud-workstation.yml",
        "darwin-business.yml",
        "darwin-personal.yml",
        "home-primary.yml",
        "home-secondary.yml",
    )

    def test_leaf_follows_chezmoi_with_its_tag(self):
        for playbook in self.PLAYBOOKS:
            with self.subTest(playbook=playbook):
                play = yaml.safe_load((REPO_ROOT / playbook).read_text())[0]
                roles = [r["role"] for r in play["roles"]]
                self.assertEqual(roles[roles.index("chezmoi") + 1], "leaf")
                self.assertEqual(play["roles"][roles.index("leaf")]["tags"], ["leaf"])


if __name__ == "__main__":
    unittest.main()
