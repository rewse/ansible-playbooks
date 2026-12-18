#!/usr/bin/env python3
"""Tests for the database connection strings in Home Assistant's secrets."""

import pathlib
import re
import unittest
import urllib.parse

import jinja2
import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
ROLE = REPO_ROOT / "roles" / "homeassistant"
SECRETS = ROLE / "templates" / "secrets.yaml.j2"
SYNC = (
    REPO_ROOT
    / "roles"
    / "homeassistant_ha_secondary"
    / "templates"
    / "homeassistant-sync.j2"
)
BUNDLE = "rds-global-bundle.pem"
TLS_QUERY = {
    "sslmode": ["verify-full"],
    "sslrootcert": [f"/config/{BUNDLE}"],
}


def render_line(key, **values):
    """Render one secrets.yaml line the way the role's template task does."""
    env = jinja2.Environment(
        undefined=jinja2.StrictUndefined,
        variable_start_string="[%",
        variable_end_string="%]",
    )
    line = next(
        line for line in SECRETS.read_text().splitlines() if line.startswith(f"{key}:")
    )
    return yaml.safe_load(env.from_string(line).render(**values))[key]


class RecorderConnectionTest(unittest.TestCase):
    password = "a/b@c:d'e%f#g?h&i j"
    username = "ha/user@x"

    def render(self):
        return urllib.parse.urlsplit(
            render_line(
                "postgres_connstr",
                homeassistant_gnucash={"tls_host": "cluster.example.com"},
                homeassistant_postgres={
                    "db": "homeassistant",
                    "password": self.password,
                    "username": self.username,
                },
            )
        )

    def test_host_is_the_name_the_certificate_carries(self):
        # The recorder's stored hostname is a CNAME, which verify-full rejects.
        self.assertEqual(self.render().hostname, "cluster.example.com")

    def test_certificate_is_verified(self):
        self.assertEqual(urllib.parse.parse_qs(self.render().query), TLS_QUERY)

    def test_credentials_survive_special_characters(self):
        url = self.render()
        self.assertEqual(urllib.parse.unquote(url.username), self.username)
        self.assertEqual(urllib.parse.unquote(url.password), self.password)
        self.assertEqual(url.path, "/homeassistant")


class CaBundleTest(unittest.TestCase):
    def test_bundle_is_deployed_beside_secrets(self):
        tasks = yaml.safe_load((ROLE / "tasks" / "configuration.yml").read_text())
        dests = {
            task[module]["dest"]
            for task in tasks
            for module in ("ansible.builtin.get_url", "ansible.builtin.template")
            if module in task
        }
        self.assertIn(f"/srv/homeassistant/config/{BUNDLE}", dests)
        self.assertIn("/srv/homeassistant/config/secrets.yaml", dests)

    def test_standby_mirrors_the_bundle(self):
        # The standby renders no secrets of its own; it pulls the primary's
        # config directory, so the bundle must not be excluded from the pull.
        excludes = re.findall(r"--exclude='([^']+)'", SYNC.read_text())
        self.assertTrue(excludes)
        for pattern in excludes:
            with self.subTest(pattern=pattern):
                self.assertFalse(
                    pathlib.PurePath(BUNDLE).match(pattern.rstrip("/")),
                    f"{pattern} excludes {BUNDLE}",
                )


if __name__ == "__main__":
    unittest.main()
