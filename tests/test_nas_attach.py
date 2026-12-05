#!/usr/bin/env python3
"""Regression tests for the enclosure attach script and unit."""

import configparser
import pathlib
import re
import unittest

import jinja2
import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
NAS = REPO_ROOT / "roles" / "nas"
VARS = yaml.safe_load((NAS / "vars" / "main.yml").read_text())


def render(name: str) -> str:
    environment = jinja2.Environment(
        loader=jinja2.FileSystemLoader(NAS / "templates"),
        undefined=jinja2.StrictUndefined,
    )
    environment.filters["comment"] = lambda text: f"#\n# {text}\n#"
    environment.filters["regex_replace"] = lambda value, pattern, repl: re.sub(
        pattern, repl, value
    )
    template = environment.get_template(name)
    return template.render(
        ansible_managed="Ansible managed", nas_volumes=VARS["nas_volumes"]
    )


def function_body(script: str, name: str) -> str:
    match = re.search(rf"(?ms)^{name}\(\) \{{\n(.*?)^\}}$", script)
    assert match is not None, name
    return match.group(1)


class AttachLockTest(unittest.TestCase):
    def setUp(self):
        self.script = render("nas-attach.j2")

    def lock_path(self) -> pathlib.PurePosixPath:
        match = re.search(r"(?m)^readonly LOCK_PATH=(\S+)$", self.script)
        assert match is not None
        return pathlib.PurePosixPath(match.group(1))

    def test_lock_lives_in_a_directory_only_root_writes(self):
        # /run/lock and the temp directories let every account create files,
        # so another account could create the lock file first.
        self.assertEqual(self.lock_path().parent, pathlib.PurePosixPath("/run"))

    def test_lock_file_is_opened_by_root_alone(self):
        # flock works on a read-only descriptor, so a lock file other accounts
        # can read is one they can hold.
        main = function_body(self.script, "main")
        lines = [line.strip() for line in main.splitlines()]
        opening = next(
            index for index, line in enumerate(lines) if line.startswith("exec 9")
        )
        self.assertIn("umask 077", lines[:opening])
        self.assertIn('exec 9>>"${LOCK_PATH}"', lines)

    def test_contention_waits_then_fails(self):
        # A run that cannot take the lock must not report success, or the unit
        # ends without having brought the volumes back and nobody hears of it.
        main = function_body(self.script, "main")
        self.assertIn(
            'flock -w "${LOCK_TIMEOUT}" 9 || fail ',
            main,
        )
        match = re.search(r"(?m)^readonly LOCK_TIMEOUT=(\d+)$", self.script)
        self.assertIsNotNone(match)
        assert match is not None
        self.assertGreater(int(match.group(1)), 0)
        self.assertNotRegex(main, r"\bexit 0\b")
        self.assertNotRegex(main, r"flock -n\b")


class AttachUnitTest(unittest.TestCase):
    def test_failure_is_reported(self):
        parser = configparser.ConfigParser(interpolation=None, strict=False)
        text = "\n".join(
            line
            for line in render("nas-attach.service.j2").splitlines()
            if not line.startswith("#")
        )
        parser.read_string(text)
        self.assertEqual(parser["Unit"]["OnFailure"], "failure-notify@%n.service")
        self.assertTrue(
            (REPO_ROOT / "roles" / "ubuntu" / "files" / "failure-notify@.service")
            .read_text()
            .strip()
        )


if __name__ == "__main__":
    unittest.main()
