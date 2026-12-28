#!/usr/bin/env python3
"""Contract tests for roles that pass container credentials in a compose env file.

Keeping the credentials out of compose.yaml lets its template task show a diff
without printing them.
"""

import pathlib
import unittest

import jinja2
import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]

# Per role: the compose service, the mapping from env file names to role
# variables, and the environment that stays in compose.yaml (None when none
# does).
ROLES = {
    "couchdb": {
        "service": "couchdb",
        "env_vars": {
            "COUCHDB_USER": "admin_user",
            "COUCHDB_PASSWORD": "couchdb_password",
        },
        "environment": None,
    },
    "litellm": {
        "service": "litellm",
        "env_vars": {
            "AWS_ACCESS_KEY_ID": "litellm_aws_access_key_id",
            "AWS_SECRET_ACCESS_KEY": "litellm_aws_secret_access_key",
            "LITELLM_MASTER_KEY": "litellm_master_key",
            "LITELLM_SALT_KEY": "litellm_salt_key",
        },
        "environment": ["AWS_REGION_NAME=us-east-1"],
    },
    "nvr": {
        "service": "frigate",
        "env_vars": {
            "FRIGATE_MQTT_PASSWORD": "nvr_mqtt_password",
            "FRIGATE_MQTT_USER": "nvr_mqtt_username",
            "FRIGATE_RTSP_PASSWORD": "nvr_rtsp_password",
            "FRIGATE_RTSP_USER": "nvr_rtsp_username",
        },
        "environment": None,
    },
}


def role_dir(role: str) -> pathlib.Path:
    return REPO_ROOT / "roles" / role


def fixture_values(env_vars: dict[str, str]) -> dict[str, str]:
    # Distinct synthetic values detect swapped variables and exercise literal $.
    return {
        variable: f"test-value-{i}$1" for i, variable in enumerate(env_vars.values())
    }


def render(role: str, name: str, values: dict[str, str]) -> str:
    environment = jinja2.Environment(
        loader=jinja2.FileSystemLoader(role_dir(role) / "templates"),
        undefined=jinja2.ChainableUndefined,
    )
    environment.filters["comment"] = lambda text: f"#\n# {text}\n#"
    context = {
        "ansible_managed": "Ansible managed",
        f"__{role}_image": {"ref": "img:1@sha256:0"},
    }
    context.update(values)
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
                values = fixture_values(spec["env_vars"])
                text = render(role, "compose.yaml.j2", values)
                for value in values.values():
                    self.assertNotIn(value, text)

    def test_compose_reads_the_env_file_raw(self):
        for role, spec in ROLES.items():
            with self.subTest(role=role):
                values = fixture_values(spec["env_vars"])
                compose = yaml.safe_load(render(role, "compose.yaml.j2", values))
                service = compose["services"][spec["service"]]
                # Raw, so a value with $ reaches the container unchanged rather
                # than being interpolated by Compose.
                self.assertEqual(
                    service["env_file"],
                    [{"path": "credentials.env", "format": "raw"}],
                )
                self.assertEqual(service.get("environment"), spec["environment"])

    def test_env_file_lists_the_secrets(self):
        for role, spec in ROLES.items():
            with self.subTest(role=role):
                env_vars = spec["env_vars"]
                values = fixture_values(env_vars)
                lines = [
                    line
                    for line in render(role, "env.j2", values).splitlines()
                    if line and not line.startswith("#")
                ]
                self.assertEqual(
                    dict(line.split("=", 1) for line in lines),
                    {name: values[variable] for name, variable in env_vars.items()},
                )

    def test_env_file_task_is_root_only(self):
        for role in ROLES:
            with self.subTest(role=role):
                task = task_named(role, "container | Deploy environment file")
                template = task["ansible.builtin.template"]
                # Not .env, which Compose also reads for interpolation and
                # whose parse errors print the offending value.
                self.assertEqual(
                    template["dest"], f"/etc/compose/{role}/credentials.env"
                )
                self.assertEqual(
                    (template["owner"], template["group"], template["mode"]),
                    ("root", "root", "0600"),
                )
                self.assertIs(task["no_log"], True)
                # Start containers recreates the container when the env file
                # changes, so a handler would recreate it a second time.
                self.assertNotIn("notify", task)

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
                # Only under --diff, and only once the deployed file is known
                # to hold none of the credential names, because removing them
                # would print the values on the "-" side.
                self.assertEqual(
                    task["diff"],
                    "{{ ansible_diff_mode and "
                    f"__{role}_inline_credentials.rc == 1 }}}}",
                )
                self.assertEqual(task["ansible.builtin.template"]["mode"], "0644")

    def test_inline_credential_check_looks_for_every_name(self):
        for role, spec in ROLES.items():
            with self.subTest(role=role):
                names = [task["name"] for task in container_tasks(role)]
                self.assertLess(
                    names.index("container | Check for inline credentials"),
                    names.index("container | Deploy compose file"),
                )
                task = task_named(role, "container | Check for inline credentials")
                pattern = "|".join(spec["env_vars"])
                self.assertEqual(
                    task["ansible.builtin.command"]["cmd"],
                    f"grep -qsE '{pattern}' /etc/compose/{role}/compose.yaml",
                )
                self.assertEqual(task["register"], f"__{role}_inline_credentials")
                self.assertIs(task["changed_when"], False)
                self.assertIs(task["failed_when"], False)
                self.assertIs(task["check_mode"], False)

    def test_no_handler_recreates_the_container(self):
        for role in ROLES:
            with self.subTest(role=role):
                handlers = yaml.safe_load(
                    (role_dir(role) / "handlers" / "main.yml").read_text()
                )
                for handler in handlers:
                    compose = handler.get("community.docker.docker_compose_v2", {})
                    self.assertNotIn("recreate", compose, handler["name"])


class CouchdbReadyTest(unittest.TestCase):
    def test_start_notifies_the_wait(self):
        task = task_named("couchdb", "container | Start containers")
        self.assertEqual(task["notify"], "Wait for couchdb")

    def test_wait_runs_before_the_http_handlers(self):
        handlers = yaml.safe_load(
            (role_dir("couchdb") / "handlers" / "main.yml").read_text()
        )
        names = [handler["name"] for handler in handlers]
        # Handlers run in the order they are defined, and config flushes them
        # before its HTTP calls, so the wait has to precede the init script.
        self.assertLess(
            names.index("Wait for couchdb"), names.index("Run couchdb init script")
        )

    def test_wait_polls_up(self):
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
