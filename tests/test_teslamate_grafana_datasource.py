#!/usr/bin/env python3
"""Contract tests for how TeslaMate's Grafana connects to Aurora."""

import json
import pathlib
import unittest

import jinja2
import yaml

ROLES = pathlib.Path(__file__).resolve().parents[1] / "roles"
ROLE = ROLES / "teslamate"
CA_FILE = "/etc/ssl/certs/aws-rds-global-bundle.pem"
CA_MOUNT = f"/srv/teslamate/global-bundle.pem:{CA_FILE}:ro"
# The image provisions its datasource from this path; mounting over it keeps
# the image's file from defining a second TeslaMate datasource.
DATASOURCE_PATH = "/etc/grafana/provisioning/datasources/datasource.yml"
DATASOURCE_MOUNT = f"/srv/teslamate/grafana-datasource.yml:{DATASOURCE_PATH}:ro"
TLS_HOST = "database.cluster.example.test"

VARS = {
    "ansible_managed": "Ansible managed",
    "teslamate_data_dir": "/srv/teslamate",
    "teslamate_database_name": "teslamate",
    "teslamate_database_port": 5432,
    "teslamate_database_tls_host": TLS_HOST,
    "teslamate_grafana_admin_password": "DUMMY_ADMIN_PASSWORD",
    "teslamate_grafana_admin_username": "admin",
    "teslamate_grafana_database_password": "DUMMY_DB_PASSWORD",
    "teslamate_grafana_database_username": "grafana",
    "teslamate_grafana_hostname": "grafana.rewse.jp",
    "teslamate_grafana_port": 3000,
    "teslamate_port": 4001,
    "__teslamate_grafana_image": {"ref": "ghcr.io/rewse/teslamate/grafana:main"},
    "__teslamate_image": {"ref": "ghcr.io/rewse/teslamate:main"},
}


def render(name: str) -> str:
    environment = jinja2.Environment(
        loader=jinja2.FileSystemLoader(ROLE / "templates"),
        undefined=jinja2.StrictUndefined,
    )
    environment.filters["comment"] = lambda text: f"#\n# {text}\n#"
    environment.filters["to_json"] = json.dumps
    return environment.get_template(name).render(VARS)


def tasks_by_name(name: str) -> dict:
    tasks = yaml.safe_load((ROLE / "tasks" / name).read_text())
    return {task["name"]: task for task in tasks}


def as_list(value) -> list:
    return value if isinstance(value, list) else [value]


class DatasourceTest(unittest.TestCase):
    """The TeslaMate datasource authenticates the Aurora certificate."""

    @classmethod
    def setUpClass(cls):
        cls.config = yaml.safe_load(render("grafana-datasource.yml.j2"))
        (cls.datasource,) = cls.config["datasources"]

    def test_datasource_keeps_the_name_the_dashboards_use(self):
        # Provisioning finds the existing datasource by name and updates it in
        # place. Without a uid in the file, the stored uid stays as it is.
        self.assertEqual(self.datasource["name"], "TeslaMate")
        self.assertNotIn("uid", self.datasource)
        self.assertEqual(self.datasource["type"], "postgres")
        self.assertIs(self.datasource["isDefault"], True)

    def test_datasource_is_updated_on_every_start(self):
        # A version makes Grafana skip the update once the stored version has
        # reached it, so the file would stop applying.
        self.assertNotIn("version", self.datasource)
        self.assertIs(self.datasource["editable"], False)

    def test_datasource_verifies_the_certificate_and_host(self):
        json_data = self.datasource["jsonData"]
        self.assertEqual(json_data["sslmode"], "verify-full")
        self.assertEqual(json_data["tlsConfigurationMethod"], "file-path")
        self.assertEqual(json_data["sslRootCertFile"], CA_FILE)
        # The certificate names the cluster endpoint, not a CNAME pointing at it.
        self.assertEqual(self.datasource["url"], f"{TLS_HOST}:5432")

    def test_datasource_reads_credentials_from_the_environment(self):
        # The file is world-readable for the grafana user, so the password
        # stays in the 0600 environment file.
        self.assertEqual(self.datasource["user"], "$DATABASE_USER")
        self.assertEqual(
            self.datasource["secureJsonData"], {"password": "$DATABASE_PASS"}
        )
        self.assertEqual(self.datasource["jsonData"]["database"], "$DATABASE_NAME")
        text = render("grafana-datasource.yml.j2")
        self.assertNotIn(VARS["teslamate_grafana_database_password"], text)

    def test_image_fallback_does_not_skip_verification(self):
        # If the role's file were not mounted, the image's file would take
        # sslmode from this variable.
        lines = render("grafana.env.j2").splitlines()
        self.assertIn("DATABASE_SSL_MODE=verify-full", lines)
        self.assertNotIn("DATABASE_SSL_MODE=require", lines)


class ComposeTest(unittest.TestCase):
    def test_grafana_mounts_the_datasource_and_the_ca_bundle(self):
        compose = yaml.safe_load(render("compose.yaml.j2"))
        volumes = compose["services"]["teslamate-grafana"]["volumes"]
        self.assertIn(CA_MOUNT, volumes)
        self.assertIn(DATASOURCE_MOUNT, volumes)


class ConfigTasksTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tasks = tasks_by_name("config.yml")

    def test_ca_bundle_change_restarts_both_containers(self):
        task = self.tasks["config | Download Amazon RDS CA bundle"]
        self.assertEqual(
            sorted(as_list(task["notify"])),
            ["Restart teslamate", "Restart teslamate-grafana"],
        )

    def test_env_files_update_their_own_service(self):
        self.assertEqual(
            self.tasks["config | Deploy environment file"]["notify"],
            "Update teslamate",
        )
        self.assertEqual(
            self.tasks["config | Deploy Grafana environment file"]["notify"],
            "Update teslamate-grafana",
        )

    def test_handlers_converge_once(self):
        handlers = {
            h["name"]: h
            for h in yaml.safe_load((ROLE / "handlers" / "main.yml").read_text())
        }
        names = list(handlers)
        for service in ("teslamate", "teslamate-grafana"):
            with self.subTest(service=service):
                update = handlers[f"Update {service}"][
                    "community.docker.docker_compose_v2"
                ]
                restart = handlers[f"Restart {service}"][
                    "community.docker.docker_compose_v2"
                ]
                self.assertEqual(
                    (update["state"], update["services"], update["pull"]),
                    ("present", [service], "never"),
                )
                self.assertNotIn("recreate", update)
                self.assertEqual(
                    (restart["state"], restart["services"]), ("restarted", [service])
                )
                self.assertNotIn("recreate", restart)
                self.assertLess(
                    names.index(f"Update {service}"), names.index(f"Restart {service}")
                )

    def test_datasource_file_is_deployed_readable_by_grafana(self):
        task = self.tasks["config | Deploy Grafana datasource file"]
        template = task["ansible.builtin.template"]
        self.assertEqual(template["src"], "grafana-datasource.yml.j2")
        self.assertEqual(
            template["dest"], "{{ teslamate_data_dir }}/grafana-datasource.yml"
        )
        # Grafana runs as uid 472 and reads the bind-mounted file.
        self.assertEqual(template["mode"], "0644")
        self.assertEqual(task["notify"], "Restart teslamate-grafana")


if __name__ == "__main__":
    unittest.main()
