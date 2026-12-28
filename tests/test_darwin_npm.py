#!/usr/bin/env python3
"""Contract tests for the darwin role's npm handling."""

import json
import pathlib
import unittest

import yaml
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar
from ansible.template import trust_as_template

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
ROLE = REPO_ROOT / "roles" / "darwin"

LEGACY_EXISTS = "__darwin_npm_legacy.stat.exists"


def render(expression: str, variables: dict):
    templar = Templar(loader=DataLoader(), variables=variables)
    return templar.template(trust_as_template(expression))


def tasks(component: str) -> list[dict]:
    return yaml.safe_load((ROLE / "tasks" / f"{component}.yml").read_text())


def task(component: str, name: str) -> dict:
    return next(t for t in tasks(component) if t["name"] == name)


class NpmTest(unittest.TestCase):
    def test_upgrade_does_not_update_npm(self):
        for t in tasks("upgrade"):
            self.assertNotIn(
                "npm install -g npm", str(t.get("ansible.builtin.command", ""))
            )

    def test_select_skips_npm(self):
        outdated = {
            "ctx7": {"current": "0.13.8", "latest": "0.14.0"},
            "npm": {"current": "12.2.3", "latest": "12.3.0"},
        }
        fact = task("npm", "npm | Select packages with a newer release")[
            "ansible.builtin.set_fact"
        ]
        updates = render(
            fact["__darwin_npm_updates"],
            {"__darwin_npm_outdated": {"stdout": json.dumps(outdated)}},
        )
        if isinstance(updates, str):
            updates = yaml.safe_load(updates)
        self.assertEqual(list(updates), ["ctx7@0.14.0"])

    def test_legacy_npm_is_removed_then_node_relinked(self):
        names = [t["name"] for t in tasks("npm")]
        remove = task("npm", "npm | Remove legacy global npm")
        relink = task("npm", "npm | Relink node")
        self.assertLess(names.index(remove["name"]), names.index(relink["name"]))
        self.assertEqual(
            task("npm", "npm | Check legacy global npm")["ansible.builtin.stat"][
                "path"
            ],
            "/opt/homebrew/lib/node_modules/npm",
        )
        self.assertEqual(
            remove["ansible.builtin.file"]["path"], "/opt/homebrew/lib/node_modules/npm"
        )
        self.assertEqual(remove["ansible.builtin.file"]["state"], "absent")
        self.assertEqual(
            relink["ansible.builtin.command"], "brew link --overwrite node"
        )
        self.assertEqual(remove["when"], LEGACY_EXISTS)
        self.assertEqual(relink["when"], LEGACY_EXISTS)


if __name__ == "__main__":
    unittest.main()
