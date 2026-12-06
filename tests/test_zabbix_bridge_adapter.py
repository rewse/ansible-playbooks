#!/usr/bin/env python3
"""Contract tests for the zabbix_bridge_adapter role."""

import pathlib
import unittest

import jinja2
import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
ROLE = REPO_ROOT / "roles" / "zabbix_bridge_adapter"
CONF = "/etc/zabbix/zabbix_bridge_adapter.conf"
SERVER_ID = "019fb1f9-0000-0000-0000-000000000000"


def load_yaml(path: pathlib.Path):
    return yaml.safe_load(path.read_text())


def role_vars() -> dict:
    return load_yaml(ROLE / "vars" / "main.yml")


def tasks_by_name(name: str) -> dict:
    return {task["name"]: task for task in load_yaml(ROLE / "tasks" / name)}


def render(name: str, **overrides) -> str:
    environment = jinja2.Environment(
        loader=jinja2.FileSystemLoader(ROLE / "templates"),
        undefined=jinja2.StrictUndefined,
    )
    environment.filters["comment"] = lambda text: f"#\n# {text}\n#"
    variables = role_vars()
    context = {
        "ansible_managed": "Ansible managed",
        "zabbix_bridge_adapter_api_url": variables["zabbix_bridge_adapter_api_url"],
        "zabbix_bridge_adapter_listen_port": variables[
            "zabbix_bridge_adapter_listen_port"
        ],
        "zabbix_bridge_adapter_server_id": SERVER_ID,
    }
    context.update(overrides)
    return environment.get_template(name).render(**context)


class ZabbixBridgeAdapterRoleTest(unittest.TestCase):
    def test_components_are_imported_in_order(self):
        imports = [
            (task["ansible.builtin.import_tasks"], task["tags"])
            for task in load_yaml(ROLE / "tasks" / "main.yml")
        ]
        self.assertEqual(
            imports,
            [
                ("package.yml", ["zabbix_bridge_adapter_package"]),
                # license reads the config, which must name ZabbixAPIURL.
                ("config.yml", ["zabbix_bridge_adapter_config"]),
                ("license.yml", ["zabbix_bridge_adapter_license"]),
                ("service.yml", ["zabbix_bridge_adapter_service"]),
            ],
        )

    def test_role_runs_on_home_primary_before_zabbix_mcp(self):
        roles = load_yaml(REPO_ROOT / "home-primary.yml")[0]["roles"]
        names = [entry["role"] for entry in roles]
        index = names.index("zabbix_bridge_adapter")
        self.assertEqual(names[index + 1], "zabbix_mcp")
        self.assertEqual(roles[index]["tags"], ["zabbix_bridge_adapter"])

    def test_series_follows_zabbix_server(self):
        server = load_yaml(REPO_ROOT / "roles" / "zabbix_server" / "vars" / "main.yml")
        self.assertEqual(role_vars()["zabbix_bridge_adapter_version"], "8.0")
        self.assertEqual(
            role_vars()["zabbix_bridge_adapter_version"],
            server["zabbix_server_version"],
        )

    def test_package_installs_the_adapter_from_the_series_repository(self):
        tasks = tasks_by_name("package.yml")
        deb = tasks["package | Install zabbix-release package"]["ansible.builtin.apt"][
            "deb"
        ]
        server_deb = load_yaml(
            REPO_ROOT / "roles" / "zabbix_server" / "tasks" / "package.yml"
        )[0]["ansible.builtin.apt"]["deb"]
        self.assertEqual(
            deb,
            server_deb.replace(
                "zabbix_server_version", "zabbix_bridge_adapter_version"
            ),
        )
        apt = tasks["package | Install package"]["ansible.builtin.apt"]
        self.assertEqual(apt["name"], "zabbix-bridge-adapter")
        self.assertIs(apt["update_cache"], True)
        # A dry run that would first add the repository cannot resolve the
        # package yet.
        self.assertEqual(
            tasks["package | Install package"]["when"],
            "not (ansible_check_mode and __zabbix_bridge_adapter_release is changed)",
        )


USER_EXISTS = "(ansible_facts.getent_passwd | default({})).get('zabbix-bridge-adapter') is not none"


class ZabbixBridgeAdapterLicenseTest(unittest.TestCase):
    def test_service_user_is_looked_up_first(self):
        tasks = load_yaml(ROLE / "tasks" / "license.yml")
        self.assertEqual(tasks[0]["name"], "license | Look up service user")
        self.assertEqual(
            tasks[0]["ansible.builtin.getent"],
            {"database": "passwd", "key": "zabbix-bridge-adapter", "fail_key": False},
        )

    def test_status_is_read_without_changes(self):
        task = tasks_by_name("license.yml")["license | Read EULA status"]
        # Without the package the user does not exist, and becoming it can
        # fail before failed_when applies.
        self.assertEqual(task["when"], USER_EXISTS)
        self.assertEqual(
            task["ansible.builtin.command"]["argv"],
            ["zabbix_bridge_adapter", "-c", CONF, "license", "status"],
        )
        self.assertEqual(task["become_user"], "zabbix-bridge-adapter")
        self.assertIs(task["become"], True)
        # The service user's home is DataDir, which must hold only the
        # adapter's own files.
        self.assertEqual(task["vars"], {"ansible_remote_tmp": "/tmp"})
        self.assertIs(task["changed_when"], False)
        self.assertIs(task["failed_when"], False)
        self.assertIs(task["check_mode"], False)
        self.assertEqual(task["register"], "__zabbix_bridge_adapter_license")

    def test_accept_runs_only_for_the_configured_version_when_not_accepted(self):
        variables = role_vars()
        self.assertEqual(variables["zabbix_bridge_adapter_eula_version"], "2026-09-29")
        self.assertEqual(
            variables["zabbix_bridge_adapter_eula_accepted"],
            'EULA "{{ zabbix_bridge_adapter_eula_version }}" is accepted',
        )
        task = tasks_by_name("license.yml")["license | Accept EULA"]
        self.assertEqual(
            task["ansible.builtin.command"]["argv"],
            [
                "zabbix_bridge_adapter",
                "-c",
                CONF,
                "license",
                "accept",
                "--non-interactive",
                "--version",
                "{{ zabbix_bridge_adapter_eula_version }}",
            ],
        )
        self.assertEqual(task["become_user"], "zabbix-bridge-adapter")
        self.assertIs(task["become"], True)
        # The service user's home is DataDir, which must hold only the
        # adapter's own files.
        self.assertEqual(task["vars"], {"ansible_remote_tmp": "/tmp"})
        self.assertEqual(
            task["when"],
            [
                USER_EXISTS,
                (
                    "zabbix_bridge_adapter_eula_accepted not in "
                    "__zabbix_bridge_adapter_license.stdout"
                ),
            ],
        )
        self.assertIs(task["changed_when"], True)
        self.assertEqual(task["notify"], "Restart zabbix-bridge-adapter")


class ZabbixBridgeAdapterConfigTest(unittest.TestCase):
    def test_local_config_sets_the_spec_values(self):
        text = render("90-local.conf.j2")
        self.assertTrue(text.startswith("#\n# Ansible managed\n#"))
        lines = text.splitlines()
        for expected in (
            f"ServerId={SERVER_ID}",
            "ZabbixAPIURL=https://rewse.jp/zabbix/api_jsonrpc.php",
            "ZabbixAPITLSConnect=verify_full",
            "ZabbixAPITLSCAFile=/etc/ssl/certs/ca-certificates.crt",
            "ListenIP=127.0.0.1",
            "ListenPort=10054",
            # The health service starts even when this is unset, on 8081,
            # which zabbix-mcp holds, and the adapter then exits.
            "ListenHealthPort=10055",
        ):
            with self.subTest(line=expected):
                self.assertIn(expected, lines)

    def test_local_config_leaves_methods_alone(self):
        text = render("90-local.conf.j2")
        self.assertNotRegex(text, r"(?m)^AllowedAPIMethods=")

    def test_local_config_task_hides_the_server_id(self):
        task = tasks_by_name("config.yml")["config | Deploy local config"]
        template = task["ansible.builtin.template"]
        self.assertEqual(template["src"], "90-local.conf.j2")
        self.assertEqual(
            template["dest"], "/etc/zabbix/zabbix_bridge_adapter.d/90-local.conf"
        )
        self.assertEqual(template["owner"], "root")
        self.assertEqual(template["group"], "zabbix-bridge-adapter")
        self.assertEqual(template["mode"], "0640")
        self.assertIs(task["no_log"], True)
        self.assertEqual(task["notify"], "Restart zabbix-bridge-adapter")
        self.assertIn("op://ansible/", role_vars()["zabbix_bridge_adapter_server_id"])


class ZabbixBridgeAdapterServiceTest(unittest.TestCase):
    def test_service_is_enabled_and_started(self):
        task = tasks_by_name("service.yml")["service | Enable and start service"]
        self.assertEqual(
            task["ansible.builtin.systemd"],
            {"name": "zabbix-bridge-adapter", "enabled": True, "state": "started"},
        )
        self.assertEqual(task["when"], "not ansible_check_mode")

    def test_restart_handler_skips_check_mode(self):
        handlers = {h["name"]: h for h in load_yaml(ROLE / "handlers" / "main.yml")}
        handler = handlers["Restart zabbix-bridge-adapter"]
        self.assertEqual(
            handler["ansible.builtin.systemd"],
            {"name": "zabbix-bridge-adapter", "state": "restarted"},
        )
        self.assertEqual(handler["when"], "not ansible_check_mode")


if __name__ == "__main__":
    unittest.main()
