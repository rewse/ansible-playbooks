#!/usr/bin/env python3
"""Contract tests for how roles authenticate their git checkouts."""

import pathlib
import subprocess
import unittest

import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
MONEY = REPO_ROOT / "roles" / "zabbix_money_market"
KEY = "/root/.ssh/id_rsa_stock_price_fetcher"


def task(path: pathlib.Path, name: str) -> dict:
    return next(t for t in yaml.safe_load(path.read_text()) if t["name"] == name)


class GitCheckoutKeyTest(unittest.TestCase):
    # The hosts no longer hold the personal key; it lives only in the Macs'
    # 1Password agent.
    def test_no_role_reads_the_personal_key(self):
        tracked = subprocess.run(
            ["git", "grep", "-lE", "id_rsa($|[^_])", "--", "roles", "inventory"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(tracked.stdout, "")

    def test_deploy_key_is_generated_as_rsa_4096(self):
        values = yaml.safe_load((MONEY / "vars" / "main.yml").read_text())
        self.assertEqual(values["zabbix_money_market_deploy_key"], KEY)
        args = task(MONEY / "tasks" / "app.yml", "app | Generate deploy key")[
            "community.crypto.openssh_keypair"
        ]
        self.assertEqual(args["path"], "{{ zabbix_money_market_deploy_key }}")
        self.assertEqual(args["type"], "rsa")
        self.assertEqual(args["size"], 4096)

    def test_checkout_uses_the_deploy_key(self):
        git = task(MONEY / "tasks" / "app.yml", "app | Check out repository")
        self.assertEqual(
            git["ansible.builtin.git"]["key_file"],
            "{{ zabbix_money_market_deploy_key }}",
        )

    def test_checkout_skips_in_check_mode_without_the_key(self):
        git = task(MONEY / "tasks" / "app.yml", "app | Check out repository")
        when = (
            git["when"] if isinstance(git["when"], str) else " and ".join(git["when"])
        )
        self.assertIn("ansible_check_mode", when)
        self.assertIn("__zabbix_money_market_deploy_key", when)

    def test_orascript_is_checked_out_over_https(self):
        git = task(
            REPO_ROOT / "roles" / "database_client" / "tasks" / "orascript.yml",
            "orascript | Check out repository",
        )["ansible.builtin.git"]
        self.assertEqual(git["repo"], "https://github.com/rewse/orascript.git")
        self.assertNotIn("key_file", git)


if __name__ == "__main__":
    unittest.main()
