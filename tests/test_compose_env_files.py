#!/usr/bin/env python3
"""Contract tests for roles that pass container credentials in a compose .env file.

Keeping the credentials out of compose.yaml lets its template task show a diff
without printing them.
"""

import pathlib
import unittest

import jinja2
import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]

# Per role: the compose service, an env name whose presence in a deployed
# compose.yaml means it still holds the credentials inline, the role variables
# holding credentials (with sentinel values), the .env lines they must produce,
# and the environment that stays in compose.yaml (None when none does).
ROLES = {
    "couchdb": {
        "service": "couchdb",
        "inline_marker": "COUCHDB_PASSWORD",
        "secrets": {
            "admin_user": "sentinel-user",
            "couchdb_password": "sentinel-pass$1",
        },
        "env": {
            "COUCHDB_USER": "sentinel-user",
            "COUCHDB_PASSWORD": "sentinel-pass$1",
        },
        "environment": None,
    },
    "litellm": {
        "service": "litellm",
        "inline_marker": "AWS_SECRET_ACCESS_KEY",
        "secrets": {
            "litellm_aws_access_key_id": "sentinel-akid",
            "litellm_aws_secret_access_key": "sentinel-secret$1",
            "litellm_master_key": "sentinel-master",
            "litellm_salt_key": "sentinel-salt",
        },
        "env": {
            "AWS_ACCESS_KEY_ID": "sentinel-akid",
            "AWS_SECRET_ACCESS_KEY": "sentinel-secret$1",
            "LITELLM_MASTER_KEY": "sentinel-master",
            "LITELLM_SALT_KEY": "sentinel-salt",
        },
        "environment": ["AWS_REGION_NAME=us-east-1"],
    },
    "nvr": {
        "service": "frigate",
        "inline_marker": "FRIGATE_RTSP_PASSWORD",
        "secrets": {
            "nvr_mqtt_password": "sentinel-mqtt$1",
            "nvr_mqtt_username": "sentinel-mqtt-user",
            "nvr_rtsp_password": "sentinel-rtsp",
            "nvr_rtsp_username": "sentinel-rtsp-user",
        },
        "env": {
            "FRIGATE_MQTT_PASSWORD": "sentinel-mqtt$1",
            "FRIGATE_MQTT_USER": "sentinel-mqtt-user",
            "FRIGATE_RTSP_PASSWORD": "sentinel-rtsp",
            "FRIGATE_RTSP_USER": "sentinel-rtsp-user",
        },
        "environment": None,
    },
}


def role_dir(role: str) -> pathlib.Path:
    return REPO_ROOT / "roles" / role


def render(role: str, name: str, spec: dict) -> str:
    environment = jinja2.Environment(
        loader=jinja2.FileSystemLoader(role_dir(role) / "templates"),
        undefined=jinja2.ChainableUndefined,
    )
    environment.filters["comment"] = lambda text: f"#\n# {text}\n#"
    context = {
        "ansible_managed": "Ansible managed",
        f"__{role}_image": {"ref": "img:1@sha256:0"},
    }
    context.update(spec["secrets"])
    return environment.get_template(name).render(**context)


def container_tasks(role: str) -> list:
    return yaml.safe_load((role_dir(role) / "tasks" / "container.yml").read_text())


def task_named(role: str, name: str) -> dict:
    return next(task for task in container_tasks(role) if task["name"] == name)


def handler_named(role: str, name: str) -> dict:
    handlers = yaml.safe_load((role_dir(role) / "handlers" / "main.yml").read_text())
    return next(handler for handler in handlers if handler["name"] == name)


class ComposeEnvFileTest(unittest.TestCase):
    def test_compose_carries_no_secret(self):
        for role, spec in ROLES.items():
            with self.subTest(role=role):
                text = render(role, "compose.yaml.j2", spec)
                for value in spec["secrets"].values():
                    self.assertNotIn(value, text)

    def test_compose_reads_the_env_file_raw(self):
        for role, spec in ROLES.items():
            with self.subTest(role=role):
                compose = yaml.safe_load(render(role, "compose.yaml.j2", spec))
                service = compose["services"][spec["service"]]
                # Raw, so a value with $ reaches the container unchanged rather
                # than being interpolated by Compose.
                self.assertEqual(
                    service["env_file"], [{"path": ".env", "format": "raw"}]
                )
                self.assertEqual(service.get("environment"), spec["environment"])

    def test_env_file_lists_the_secrets(self):
        for role, spec in ROLES.items():
            with self.subTest(role=role):
                lines = [
                    line
                    for line in render(role, "env.j2", spec).splitlines()
                    if line and not line.startswith("#")
                ]
                self.assertEqual(
                    dict(line.split("=", 1) for line in lines), spec["env"]
                )

    def test_env_file_task_is_root_only_and_recreates(self):
        for role in ROLES:
            with self.subTest(role=role):
                task = task_named(role, "container | Deploy environment file")
                template = task["ansible.builtin.template"]
                self.assertEqual(template["dest"], f"/etc/compose/{role}/.env")
                self.assertEqual(
                    (template["owner"], template["group"], template["mode"]),
                    ("root", "root", "0600"),
                )
                self.assertIs(task["no_log"], True)
                self.assertEqual(task["notify"], f"Recreate {role}")

    def test_env_file_follows_the_compose_directory(self):
        for role in ROLES:
            with self.subTest(role=role):
                names = [task["name"] for task in container_tasks(role)]
                self.assertLess(
                    names.index("container | Create compose directory"),
                    names.index("container | Deploy environment file"),
                )

    def test_compose_task_shows_its_diff(self):
        for role in ROLES:
            with self.subTest(role=role):
                task = task_named(role, "container | Deploy compose file")
                # Shown unless the deployed file still holds the credentials
                # inline, whose removal would print them on the "-" side.
                self.assertEqual(
                    task["diff"], f"{{{{ __{role}_inline_credentials.rc != 0 }}}}"
                )
                self.assertEqual(task["ansible.builtin.template"]["mode"], "0644")

    def test_inline_credential_check_reads_names_only(self):
        for role, spec in ROLES.items():
            with self.subTest(role=role):
                names = [task["name"] for task in container_tasks(role)]
                self.assertLess(
                    names.index("container | Check for inline credentials"),
                    names.index("container | Deploy compose file"),
                )
                task = task_named(role, "container | Check for inline credentials")
                key = spec["inline_marker"]
                self.assertIn(key, spec["env"])
                self.assertEqual(
                    task["ansible.builtin.command"]["cmd"],
                    f"grep -qsF {key}= /etc/compose/{role}/compose.yaml",
                )
                self.assertEqual(task["register"], f"__{role}_inline_credentials")
                self.assertIs(task["changed_when"], False)
                self.assertIs(task["failed_when"], False)
                self.assertIs(task["check_mode"], False)

    def test_recreate_handler_rereads_the_env_file(self):
        for role in ROLES:
            with self.subTest(role=role):
                handler = handler_named(role, f"Recreate {role}")
                compose = handler["community.docker.docker_compose_v2"]
                self.assertEqual(compose["project_src"], f"/etc/compose/{role}")
                self.assertEqual(
                    (compose["state"], compose["recreate"]), ("present", "always")
                )
                self.assertEqual(handler["when"], "not ansible_check_mode")


class CouchdbRecreateTest(unittest.TestCase):
    def test_recreate_waits_before_the_http_handlers(self):
        handlers = yaml.safe_load(
            (role_dir("couchdb") / "handlers" / "main.yml").read_text()
        )
        names = [handler["name"] for handler in handlers]
        self.assertEqual(
            handler_named("couchdb", "Recreate couchdb")["notify"], "Wait for couchdb"
        )
        # Handlers run in the order they are defined, so the wait has to come
        # after the recreate and before the init script that calls CouchDB.
        self.assertLess(
            names.index("Recreate couchdb"), names.index("Wait for couchdb")
        )
        self.assertLess(
            names.index("Wait for couchdb"), names.index("Run couchdb init script")
        )

    def test_wait_polls_up_with_credentials(self):
        handler = handler_named("couchdb", "Wait for couchdb")
        uri = handler["ansible.builtin.uri"]
        self.assertEqual(uri["url"], "{{ couchdb_url }}/_up")
        self.assertIs(uri["force_basic_auth"], True)
        self.assertGreater(handler["retries"], 0)
        self.assertIn("until", handler)
        self.assertIs(handler["no_log"], True)
        self.assertEqual(handler["when"], "not ansible_check_mode")


if __name__ == "__main__":
    unittest.main()
