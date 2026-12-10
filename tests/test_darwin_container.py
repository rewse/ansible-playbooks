#!/usr/bin/env python3
"""Contract tests for the darwin role's container component."""

import pathlib
import unittest

import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
ROLE = REPO_ROOT / "roles" / "darwin"

VERSION_DIFFERS = "__darwin_container_installed != __darwin_container.version"


def tasks() -> list[dict]:
    return yaml.safe_load((ROLE / "tasks" / "container.yml").read_text())


def task(name: str) -> dict:
    return next(t for t in tasks() if t["name"] == name)


def when_text(t: dict) -> str:
    when = t.get("when", "")
    return when if isinstance(when, str) else " and ".join(when)


class ContainerTest(unittest.TestCase):
    def test_homebrew_formula_is_not_listed(self):
        packages = yaml.safe_load((ROLE / "vars" / "main.yml").read_text())[
            "darwin_packages"
        ]
        self.assertNotIn("container", packages)

    def test_release_is_the_signed_pkg(self):
        fact = task("container | Resolve aged release")["ansible.builtin.set_fact"]
        self.assertIn("'github-release:apple/container'", fact["__darwin_container"])
        self.assertIn(
            "asset='container-{version}-installer-signed.pkg'",
            fact["__darwin_container"],
        )

    def test_download_checks_the_sha256(self):
        get = task("container | Download installer")["ansible.builtin.get_url"]
        self.assertEqual(get["url"], "{{ __darwin_container.url }}")
        self.assertEqual(get["checksum"], "{{ __darwin_container.checksum }}")
        self.assertEqual(
            get["dest"],
            "{{ ansible_facts['env']['HOME'] }}/Library/Caches/"
            "{{ __darwin_container.url | basename }}",
        )

    def test_receipt_check_never_fails_or_changes(self):
        check = task("container | Check installed version")
        self.assertEqual(
            check["ansible.builtin.command"]["argv"],
            ["pkgutil", "--pkg-info", "com.apple.container-installer"],
        )
        self.assertEqual(check["register"], "__darwin_container_receipt")
        self.assertIs(check["changed_when"], False)
        self.assertIs(check["failed_when"], False)
        self.assertIs(check["check_mode"], False)

    def test_install_runs_only_when_the_version_differs(self):
        read = task("container | Read installed version")["ansible.builtin.set_fact"]
        self.assertIn(
            "__darwin_container_receipt.stdout", read["__darwin_container_installed"]
        )
        self.assertIn("default('')", read["__darwin_container_installed"])
        install = task("container | Install package")
        self.assertTrue(install["become"])
        argv = install["ansible.builtin.command"]["argv"]
        self.assertEqual(argv[:2], ["installer", "-pkg"])
        self.assertEqual(argv[-2:], ["-target", "/"])
        self.assertIn(VERSION_DIFFERS, when_text(install))

    def test_only_the_install_and_its_check_use_become(self):
        for t in tasks():
            if t["name"] not in (
                "container | Check become access",
                "container | Install package",
            ):
                self.assertNotIn("become", t, t["name"])

    # A run without -K must fail before it stops the service; the rerun with -K
    # would see the service stopped and not start it again.
    def test_become_is_checked_before_the_service_stops(self):
        check = task("container | Check become access")
        self.assertIn("ansible.builtin.ping", check)
        self.assertTrue(check["become"])
        self.assertEqual(check["when"][0], VERSION_DIFFERS)
        self.assertIn("not ansible_check_mode", when_text(check))
        names = [t["name"] for t in tasks()]
        self.assertLess(
            names.index("container | Check become access"),
            names.index("container | Stop service"),
        )

    def test_install_skips_check_mode(self):
        for name in ("container | Stop service", "container | Install package"):
            self.assertIn("not ansible_check_mode", when_text(task(name)), name)
        report = task("container | Report installation deferred in check mode")
        self.assertEqual(report["ansible.builtin.debug"]["verbosity"], 0)
        self.assertIn("ansible_check_mode", when_text(report))

    def test_service_is_stopped_only_when_it_was_running(self):
        check = task("container | Check service")
        self.assertEqual(
            check["ansible.builtin.command"]["argv"], ["container", "system", "status"]
        )
        self.assertIs(check["failed_when"], False)
        self.assertIs(check["check_mode"], False)
        stop = task("container | Stop service")
        self.assertIn("__darwin_container_service.rc == 0", when_text(stop))
        # Without the version check first, a run with nothing to install reads
        # the rc of a skipped task.
        self.assertEqual(stop["when"][0], VERSION_DIFFERS)
        self.assertEqual(
            stop["ansible.builtin.command"]["argv"], ["container", "system", "stop"]
        )
        self.assertNotIn(
            "__darwin_container_service",
            when_text(task("container | Install package")),
        )

    # youth's chezmoi wrapper adds the ExternalHD --app-root on system start;
    # the playbook would bypass it and start on the default app root.
    def test_playbook_never_starts_the_service(self):
        for t in tasks():
            argv = t.get("ansible.builtin.command", {}).get("argv", [])
            self.assertNotEqual(argv[-2:], ["system", "start"], t["name"])
        self.assertNotIn("container | Start service", [t["name"] for t in tasks()])

    def test_stopped_service_is_reported(self):
        report = task("container | Report stopped service")
        self.assertEqual(report["ansible.builtin.debug"]["verbosity"], 0)
        self.assertIn("container system start", report["ansible.builtin.debug"]["msg"])
        self.assertEqual(report["when"][0], VERSION_DIFFERS)
        self.assertIn("__darwin_container_service.rc == 0", when_text(report))
        self.assertIn("not ansible_check_mode", when_text(report))

    def test_commands_declare_changed_when(self):
        for t in tasks():
            if "ansible.builtin.command" in t:
                self.assertIn("changed_when", t, t["name"])

    def test_tasks_run_in_order(self):
        names = [t["name"] for t in tasks()]
        self.assertLess(
            names.index("container | Check service"),
            names.index("container | Stop service"),
        )
        self.assertLess(
            names.index("container | Stop service"),
            names.index("container | Install package"),
        )
        self.assertLess(
            names.index("container | Install package"),
            names.index("container | Report stopped service"),
        )

    def test_homebrew_formula_is_removed_last(self):
        names = [t["name"] for t in tasks()]
        self.assertEqual(names[-1], "container | Remove Homebrew formula")
        brew = task("container | Remove Homebrew formula")["community.general.homebrew"]
        self.assertEqual((brew["name"], brew["state"]), ("container", "absent"))

    def test_older_installers_are_removed_but_not_the_current_one(self):
        find = task("container | Find older installers")["ansible.builtin.find"]
        self.assertEqual(find["patterns"], "container-*-installer-signed.pkg")
        self.assertEqual(find["excludes"], "{{ __darwin_container.url | basename }}")

    def test_component_is_imported_after_package_with_its_tags(self):
        imports = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
        names = [t["ansible.builtin.import_tasks"] for t in imports]
        self.assertEqual(names[names.index("package.yml") + 1], "container.yml")
        self.assertEqual(
            imports[names.index("container.yml")]["tags"],
            ["darwin_container", "update"],
        )


if __name__ == "__main__":
    unittest.main()
