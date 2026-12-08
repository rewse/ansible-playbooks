#!/usr/bin/env python3
"""Contract tests for the drivelens role."""

import json
import pathlib
import unittest
import urllib.parse

import jinja2
import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
ROLE = REPO_ROOT / "roles" / "drivelens"

VARS = {
    "ansible_managed": "Ansible managed",
    "admin_email": "admin@example.com",
    "drivelens_api_token": "token",
    "drivelens_data_dir": "/srv/drivelens",
    "drivelens_database_host": "db.example.com",
    "drivelens_database_name": "teslamate",
    "drivelens_database_password": "p@ss/w%rd",
    "drivelens_database_port": 5432,
    "drivelens_database_username": "drivelens",
    "drivelens_hostname": "drivelens.rewse.jp",
    "drivelens_port": 8084,
    "__drivelens_image": {"ref": "ghcr.io/rewse/drivelens-api:v1.7.0@sha256:abc"},
}


def render(name: str, **overrides) -> str:
    environment = jinja2.Environment(
        loader=jinja2.FileSystemLoader(ROLE / "templates"),
        undefined=jinja2.StrictUndefined,
    )
    environment.filters["comment"] = lambda text: f"#\n# {text}\n#"
    environment.filters["to_json"] = json.dumps
    return environment.get_template(name).render({**VARS, **overrides})


def env_file() -> dict[str, str]:
    entries = {}
    for line in render("drivelens.env.j2").splitlines():
        if line and not line.startswith("#"):
            key, _, value = line.partition("=")
            # Compose reads a double-quoted value as a JSON-style string.
            entries[key] = json.loads(value) if value.startswith('"') else value
    return entries


def tasks(name: str) -> list[dict]:
    return yaml.safe_load((ROLE / "tasks" / name).read_text())


def task_text(name: str) -> str:
    return (ROLE / "tasks" / name).read_text()


class EnvironmentTest(unittest.TestCase):
    def test_env_sets_the_spec_values(self):
        entries = env_file()
        self.assertEqual(
            sorted(entries),
            [
                "API_TOKEN",
                "DATABASE_URL",
                "DRIVELENS_CORS_ORIGINS",
                "DRIVELENS_OWNER_KEY_MODE",
                "DRIVELENS_TRUST_PROXY_HEADERS",
                "DRIVELENS_VAPID_SUBJECT",
                "RUST_LOG",
            ],
        )
        self.assertEqual(
            entries["DRIVELENS_CORS_ORIGINS"], "https://drivelens.rewse.jp"
        )
        self.assertEqual(entries["DRIVELENS_OWNER_KEY_MODE"], "pair-only")
        self.assertEqual(entries["DRIVELENS_TRUST_PROXY_HEADERS"], "true")
        self.assertEqual(entries["DRIVELENS_VAPID_SUBJECT"], "mailto:admin@example.com")
        self.assertEqual(entries["RUST_LOG"], "info")

    def test_database_url_verifies_the_server(self):
        url = urllib.parse.urlsplit(env_file()["DATABASE_URL"])
        self.assertEqual(url.scheme, "postgres")
        self.assertEqual(url.username, "drivelens")
        self.assertEqual(urllib.parse.unquote(url.password or ""), "p@ss/w%rd")
        self.assertEqual(url.hostname, "db.example.com")
        self.assertEqual(url.port, 5432)
        self.assertEqual(url.path, "/teslamate")
        query = urllib.parse.parse_qs(url.query)
        self.assertEqual(query["sslmode"], ["verify-full"])
        self.assertEqual(
            query["sslrootcert"], ["/etc/ssl/certs/aws-rds-global-bundle.pem"]
        )


class ComposeTest(unittest.TestCase):
    def test_compose_hardens_the_container(self):
        compose = yaml.safe_load(render("compose.yaml.j2"))
        self.assertEqual(compose["name"], "drivelens")
        (service,) = compose["services"].values()
        self.assertEqual(
            service["image"], "ghcr.io/rewse/drivelens-api:v1.7.0@sha256:abc"
        )
        self.assertEqual(service["ports"], ["127.0.0.1:8084:8080"])
        self.assertIs(service["read_only"], True)
        self.assertIn("no-new-privileges:true", service["security_opt"])
        self.assertEqual(service["cap_drop"], ["all"])
        self.assertEqual(service["env_file"], ["/srv/drivelens/drivelens.env"])
        self.assertIn(
            "/srv/drivelens/global-bundle.pem:"
            "/etc/ssl/certs/aws-rds-global-bundle.pem:ro",
            service["volumes"],
        )


class TasksTest(unittest.TestCase):
    def test_container_lookup_is_temporarily_uncooled(self):
        text = task_text("container.yml")
        self.assertIn("'oci:ghcr.io/rewse/drivelens-api'", text)
        self.assertRegex(text, r"days=0\b")

    def test_main_imports_components_with_tags(self):
        imports = [
            (task["ansible.builtin.import_tasks"], task["tags"])
            for task in tasks("main.yml")
        ]
        self.assertEqual(
            imports,
            [
                ("config.yml", ["drivelens_config"]),
                ("container.yml", ["drivelens_container", "update"]),
            ],
        )

    def test_playbook_runs_the_role_among_services(self):
        play = yaml.safe_load((REPO_ROOT / "home-primary.yml").read_text())
        roles = [entry["role"] for entry in play[0]["roles"]]
        index = roles.index("drivelens")
        self.assertEqual(roles[index - 1 : index + 2][0], "docker")
        self.assertEqual(roles[index + 1], "enecoq_data_fetcher")


if __name__ == "__main__":
    unittest.main()
