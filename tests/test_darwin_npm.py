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

REPAIR = "__darwin_npm_repair"
REPAIR_TASKS = ["npm | Run node post-install", "npm | Unlink node", "npm | Link node"]
LIB_NPM = "/opt/homebrew/lib/node_modules/npm/bin/npm-cli.js"
HEALTHY = {
    "__darwin_npm_node": {"stat": {"exists": True}},
    "__darwin_npm_bin_npm": {
        "stat": {"exists": True, "lnk_target": "../Cellar/node/26.15.1_3/bin/npm"}
    },
    "__darwin_npm_bin_npx": {
        "stat": {"exists": True, "lnk_target": "../Cellar/node/26.15.1_3/bin/npx"}
    },
    "__darwin_npm_keg_npm": {"stat": {"exists": True, "lnk_source": LIB_NPM}},
}


def render(expression: str, variables: dict):
    templar = Templar(loader=DataLoader(), variables=variables)
    return templar.template(trust_as_template(expression))


def tasks(component: str) -> list[dict]:
    return yaml.safe_load((ROLE / "tasks" / f"{component}.yml").read_text())


def task(component: str, name: str) -> dict:
    return next(t for t in tasks(component) if t["name"] == name)


def names() -> list[str]:
    return [t["name"] for t in tasks("npm")]


def when_text(t: dict) -> str:
    when = t.get("when", "")
    return when if isinstance(when, str) else " and ".join(when)


def needs_repair(variables: dict) -> bool:
    fact = task("npm", "npm | Decide whether node needs repair")
    return render(fact["ansible.builtin.set_fact"][REPAIR], variables)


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

    def test_link_checks_read_the_homebrew_paths(self):
        paths = {
            "npm | Check node link": "/opt/homebrew/bin/node",
            "npm | Check npm link": "/opt/homebrew/bin/npm",
            "npm | Check npx link": "/opt/homebrew/bin/npx",
            "npm | Check keg npm link": "/opt/homebrew/opt/node/bin/npm",
        }
        for name, path in paths.items():
            self.assertEqual(task("npm", name)["ansible.builtin.stat"]["path"], path)

    def test_healthy_node_needs_no_repair(self):
        self.assertFalse(needs_repair(HEALTHY))

    def test_unlinked_node_needs_repair(self):
        variables = dict(HEALTHY)
        variables["__darwin_npm_node"] = {"stat": {"exists": False}}
        variables["__darwin_npm_bin_npm"] = {"stat": {"exists": False}}
        self.assertTrue(needs_repair(variables))

    def test_npm_link_taken_by_global_npm_needs_repair(self):
        variables = dict(HEALTHY)
        variables["__darwin_npm_bin_npm"] = {
            "stat": {
                "exists": True,
                "lnk_target": "../lib/node_modules/npm/bin/npm-cli.js",
            }
        }
        self.assertTrue(needs_repair(variables))

    def test_missing_npx_link_needs_repair(self):
        variables = dict(HEALTHY)
        variables["__darwin_npm_bin_npx"] = {"stat": {"exists": False}}
        self.assertTrue(needs_repair(variables))

    def test_npx_link_taken_by_global_npm_needs_repair(self):
        variables = dict(HEALTHY)
        variables["__darwin_npm_bin_npx"] = {
            "stat": {
                "exists": True,
                "lnk_target": "../lib/node_modules/npm/bin/npx-cli.js",
            }
        }
        self.assertTrue(needs_repair(variables))

    def test_missing_post_install_needs_repair(self):
        variables = dict(HEALTHY)
        variables["__darwin_npm_keg_npm"] = {
            "stat": {
                "exists": True,
                "lnk_source": "/opt/homebrew/Cellar/node/26.15.1_3/libexec/lib/"
                "node_modules/npm/bin/npm-cli.js",
            }
        }
        self.assertTrue(needs_repair(variables))

    def test_repair_runs_post_install_then_relinks(self):
        commands = [task("npm", n)["ansible.builtin.command"] for n in REPAIR_TASKS]
        self.assertEqual(
            commands,
            ["brew postinstall node", "brew unlink node", "brew link --overwrite node"],
        )
        order = [names().index(n) for n in REPAIR_TASKS]
        self.assertEqual(order, sorted(order))
        for name in REPAIR_TASKS:
            self.assertEqual(task("npm", name)["when"], REPAIR)

    def test_repair_comes_before_any_npm_command(self):
        last_repair = max(names().index(n) for n in REPAIR_TASKS)
        for i, t in enumerate(tasks("npm")):
            if "npm" in str(t.get("ansible.builtin.command", "")).split()[:1]:
                self.assertGreater(i, last_repair, t["name"])

    def test_check_mode_skips_outdated_while_repair_is_pending(self):
        outdated = task("npm", "npm | Find outdated global packages")
        self.assertIn(
            "not (ansible_check_mode and __darwin_npm_repair)", when_text(outdated)
        )
        report = task("npm", "npm | Report npm tasks skipped in check mode")
        self.assertEqual(report["ansible.builtin.debug"]["verbosity"], 0)
        self.assertEqual(
            when_text(report), "ansible_check_mode and __darwin_npm_repair"
        )

    def test_global_npm_directory_is_not_deleted(self):
        for t in tasks("npm"):
            path = str(t.get("ansible.builtin.file", {}).get("path", ""))
            self.assertNotEqual(path, "/opt/homebrew/lib/node_modules/npm")


if __name__ == "__main__":
    unittest.main()
