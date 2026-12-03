#!/usr/bin/env python3
"""Contract tests for the darwin role's sshd component."""

import pathlib
import plistlib
import unittest

import jinja2
import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
ROLE = REPO_ROOT / "roles" / "darwin"
CONFIG = ROLE / "files" / "000-key-only.conf"
TEMPLATE = ROLE / "templates" / "jp.rewse.sshd.plist.j2"


def render_daemon(port: int) -> dict:
    env = jinja2.Environment()
    env.filters["comment"] = lambda s, style: f"<!-- {s} -->"
    text = env.from_string(TEMPLATE.read_text()).render(
        ansible_managed="Ansible managed",
        darwin_sshd_daemon_label="jp.rewse.sshd",
        darwin_sshd_port=port,
    )
    return plistlib.loads(text.encode())


def tasks() -> list[dict]:
    return yaml.safe_load((ROLE / "tasks" / "sshd.yml").read_text())


def task(name: str) -> dict:
    return next(t for t in tasks() if t["name"] == name)


def when_text(t: dict) -> str:
    when = t["when"]
    return when if isinstance(when, str) else " and ".join(when)


class SshdTest(unittest.TestCase):
    def test_config_rejects_passwords_and_keyboard_interactive(self):
        lines = [
            line
            for line in CONFIG.read_text().splitlines()
            if line and not line.startswith("#")
        ]
        self.assertEqual(
            lines, ["PasswordAuthentication no", "KbdInteractiveAuthentication no"]
        )

    # sshd keeps the first value it reads, and macOS ships 100-macos.conf.
    def test_config_is_read_before_macos_defaults(self):
        path = yaml.safe_load((ROLE / "vars" / "main.yml").read_text())[
            "darwin_sshd_config_path"
        ]
        self.assertEqual(path, "/etc/ssh/sshd_config.d/000-key-only.conf")
        self.assertLess(pathlib.PurePath(path).name, "100-macos.conf")

    def test_copy_runs_only_when_the_file_differs(self):
        check = task("sshd | Check key-only configuration")
        self.assertEqual(
            check["ansible.builtin.stat"]["path"], "{{ darwin_sshd_config_path }}"
        )
        self.assertEqual(check["ansible.builtin.stat"]["checksum_algorithm"], "sha1")
        self.assertEqual(check["register"], "__darwin_sshd_config")
        copy = task("sshd | Copy key-only configuration")
        self.assertTrue(copy["become"])
        self.assertIn("__darwin_sshd_config.stat.checksum", when_text(copy))
        self.assertIn(
            "lookup('ansible.builtin.file', '000-key-only.conf', rstrip=false)",
            when_text(copy),
        )

    def test_config_is_validated_before_it_is_placed(self):
        copy = task("sshd | Copy key-only configuration")["ansible.builtin.copy"]
        self.assertEqual(copy["validate"], "/usr/sbin/sshd -t -f %s")
        self.assertEqual(
            (copy["src"], copy["dest"], copy["mode"]),
            ("000-key-only.conf", "{{ darwin_sshd_config_path }}", "0644"),
        )
        self.assertEqual((copy["owner"], copy["group"]), ("root", "wheel"))

    def test_keys_are_added_without_removing_others(self):
        keys = task("sshd | Authorize keys")
        module = keys["ansible.posix.authorized_key"]
        self.assertEqual(module["user"], "{{ ansible_facts['user_id'] }}")
        self.assertEqual(module["key"], "{{ item }}")
        self.assertNotIn("exclusive", module)
        self.assertEqual(
            keys["loop"], "{{ darwin_sshd_authorized_keys | default([]) }}"
        )
        self.assertNotIn("become", keys)

    def test_key_tasks_skip_without_keys(self):
        for name in (
            "sshd | Check key-only configuration",
            "sshd | Copy key-only configuration",
            "sshd | Authorize keys",
        ):
            self.assertIn(
                "darwin_sshd_authorized_keys is defined", when_text(task(name))
            )

    def test_component_is_imported_with_its_tag(self):
        imports = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
        names = [t["ansible.builtin.import_tasks"] for t in imports]
        self.assertEqual(names[names.index("security.yml") + 1], "sshd.yml")
        self.assertEqual(imports[names.index("sshd.yml")]["tags"], ["darwin_sshd"])

    def test_only_the_personal_mac_lists_keys(self):
        personal = (
            REPO_ROOT / "inventory" / "group_vars" / "darwin_personal" / "darwin.yml"
        )
        comments = [
            key.split()[-1]
            for key in yaml.safe_load(personal.read_text())[
                "darwin_sshd_authorized_keys"
            ]
        ]
        self.assertEqual(
            comments, ["tats@1password", "tats@local", "rex@atom", "rex@chemical"]
        )
        for path in (REPO_ROOT / "inventory").rglob("*.yml"):
            if path != personal:
                self.assertNotIn("darwin_sshd_authorized_keys", path.read_text())

    def test_daemon_listens_on_the_configured_port(self):
        plist = render_daemon(31022)
        self.assertEqual(plist["Label"], "jp.rewse.sshd")
        self.assertEqual(plist["Program"], "/usr/libexec/sshd-keygen-wrapper")
        self.assertEqual(plist["ProgramArguments"], ["sshd-keygen-wrapper"])
        self.assertEqual(plist["Sockets"]["Listeners"], {"SockServiceName": "31022"})

    # Apple's ssh.plist runs sessions as interactive processes and caps
    # concurrent unauthenticated connections; the daemon keeps both.
    def test_daemon_keeps_apple_session_settings(self):
        plist = render_daemon(31022)
        self.assertEqual(plist["POSIXSpawnType"], "Interactive")
        self.assertEqual(plist["inetdCompatibility"], {"Instances": 42, "Wait": False})
        self.assertIs(plist["EnableTransactions"], False)
        self.assertIs(plist["EnablePressuredExit"], False)
        self.assertIs(plist["MaterializeDatalessFiles"], True)

    def test_daemon_never_uses_port_22(self):
        listener = render_daemon(31022)["Sockets"]["Listeners"]["SockServiceName"]
        self.assertNotIn(listener, ("ssh", "22"))

    def test_port_requires_key_only_configuration(self):
        check = task("sshd | Check key-only configuration for the port")
        self.assertEqual(
            check["ansible.builtin.assert"]["that"],
            ["darwin_sshd_authorized_keys is defined"],
        )
        self.assertEqual(check["when"], "darwin_sshd_port is defined")
        names = [t["name"] for t in tasks()]
        self.assertLess(
            names.index("sshd | Check key-only configuration for the port"),
            names.index("sshd | Copy launch daemon"),
        )

    def test_template_names_its_manager(self):
        self.assertIn(
            "{{ ansible_managed | comment('xml') }}",
            TEMPLATE.read_text().splitlines()[2],
        )

    def test_daemon_constants(self):
        names = yaml.safe_load((ROLE / "vars" / "main.yml").read_text())
        self.assertEqual(names["darwin_sshd_daemon_label"], "jp.rewse.sshd")
        self.assertEqual(
            names["darwin_sshd_daemon_path"],
            "/Library/LaunchDaemons/jp.rewse.sshd.plist",
        )

    def test_daemon_is_copied_only_when_it_differs(self):
        probe = task("sshd | Check launch daemon")
        self.assertIs(probe["check_mode"], True)
        self.assertNotIn("become", probe)
        self.assertEqual(probe["register"], "__darwin_sshd_daemon")
        copy = task("sshd | Copy launch daemon")
        self.assertTrue(copy["become"])
        self.assertIn("__darwin_sshd_daemon is changed", when_text(copy))
        self.assertIn("darwin_sshd_port is defined", when_text(copy))
        module = copy["ansible.builtin.template"]
        for t in (probe["ansible.builtin.template"], module):
            self.assertEqual(
                (t["src"], t["dest"], t["owner"], t["group"], t["mode"]),
                (
                    "jp.rewse.sshd.plist.j2",
                    "{{ darwin_sshd_daemon_path }}",
                    "root",
                    "wheel",
                    "0644",
                ),
            )
        self.assertEqual(module["validate"], "/usr/bin/plutil -lint %s")
        self.assertEqual(copy["register"], "__darwin_sshd_daemon_copy")

    def test_daemon_state_is_read_without_root(self):
        state = task("sshd | Check launch daemon state")
        self.assertEqual(
            state["ansible.builtin.command"]["argv"],
            ["launchctl", "print", "system/{{ darwin_sshd_daemon_label }}"],
        )
        self.assertNotIn("become", state)
        self.assertIs(state["check_mode"], False)
        self.assertIs(state["changed_when"], False)
        self.assertIs(state["failed_when"], False)
        self.assertEqual(state["register"], "__darwin_sshd_daemon_state")

    def test_daemon_is_reloaded_after_a_change(self):
        unload = task("sshd | Unload launch daemon")
        self.assertEqual(
            unload["ansible.builtin.command"]["argv"],
            ["launchctl", "bootout", "system/{{ darwin_sshd_daemon_label }}"],
        )
        self.assertIn("__darwin_sshd_daemon_state.rc == 0", when_text(unload))
        self.assertIn("__darwin_sshd_daemon_copy is changed", when_text(unload))
        self.assertIn("darwin_sshd_port is not defined", when_text(unload))
        load = task("sshd | Load launch daemon")
        self.assertEqual(
            load["ansible.builtin.command"]["argv"],
            ["launchctl", "bootstrap", "system", "{{ darwin_sshd_daemon_path }}"],
        )
        self.assertIn("darwin_sshd_port is defined", when_text(load))
        self.assertIn("__darwin_sshd_daemon_state.rc != 0", when_text(load))
        self.assertIn("__darwin_sshd_daemon_copy is changed", when_text(load))
        for t in (unload, load):
            self.assertTrue(t["become"])
            self.assertIs(t["changed_when"], True)
        names = [t["name"] for t in tasks()]
        self.assertLess(
            names.index("sshd | Unload launch daemon"),
            names.index("sshd | Load launch daemon"),
        )

    def test_daemon_is_removed_without_a_port(self):
        stat = task("sshd | Check launch daemon file")
        self.assertEqual(
            stat["ansible.builtin.stat"]["path"], "{{ darwin_sshd_daemon_path }}"
        )
        self.assertEqual(stat["register"], "__darwin_sshd_daemon_file")
        remove = task("sshd | Remove launch daemon")
        self.assertEqual(
            remove["ansible.builtin.file"],
            {"path": "{{ darwin_sshd_daemon_path }}", "state": "absent"},
        )
        self.assertTrue(remove["become"])
        self.assertIn("darwin_sshd_port is not defined", when_text(remove))
        self.assertIn("__darwin_sshd_daemon_file.stat.exists", when_text(remove))
        self.assertEqual(
            [t["name"] for t in tasks()][-1], "sshd | Remove launch daemon"
        )

    def test_only_the_personal_mac_sets_a_port(self):
        personal = (
            REPO_ROOT / "inventory" / "group_vars" / "darwin_personal" / "darwin.yml"
        )
        self.assertEqual(
            yaml.safe_load(personal.read_text())["darwin_sshd_port"], 31022
        )
        for path in (REPO_ROOT / "inventory").rglob("*.yml"):
            if path != personal:
                self.assertNotIn("darwin_sshd_port", path.read_text())

    def test_personal_mac_accepts_the_1password_rsa_key(self):
        keys = yaml.safe_load(
            (
                REPO_ROOT
                / "inventory"
                / "group_vars"
                / "darwin_personal"
                / "darwin.yml"
            ).read_text()
        )["darwin_sshd_authorized_keys"]
        self.assertEqual(
            [k.split()[-1] for k in keys if k.startswith("ssh-rsa ")],
            ["tats@1password"],
        )


if __name__ == "__main__":
    unittest.main()
