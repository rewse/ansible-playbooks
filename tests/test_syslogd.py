"""Contract tests for the syslogd role."""

import pathlib
import unittest

import jinja2
import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
ROLE = REPO_ROOT / "roles" / "syslogd"

NETWORKS = {
    "home_private_ipv4": "192.168.0.0/24",
    "home_private_ipv6": "fd00:db8::/64",
}


def render_remote_conf() -> str:
    environment = jinja2.Environment(
        loader=jinja2.FileSystemLoader(ROLE / "templates"),
        undefined=jinja2.StrictUndefined,
        # Ansible's template module renders with trim_blocks enabled.
        trim_blocks=True,
    )
    environment.filters["comment"] = lambda text: f"#\n# {text}\n#"
    template = environment.get_template("10-remote.conf.j2")
    return template.render(ansible_managed="Ansible managed", networks=NETWORKS)


def directive_lines(config: str) -> list[str]:
    return [line for line in config.splitlines() if line and not line.startswith("#")]


def allowed_udp_senders(config: str) -> list[str]:
    senders = []
    for line in directive_lines(config):
        name, _, value = line.partition(" ")
        if name == "$AllowedSender":
            kind, _, addresses = value.partition(",")
            if kind.strip() == "UDP":
                senders += [address.strip() for address in addresses.split(",")]
    return senders


def logrotate_directives() -> list[str]:
    return [
        line.strip() for line in (ROLE / "files" / "remote").read_text().splitlines()
    ]


class RemoteSyslogSendersTest(unittest.TestCase):
    def test_accepts_udp_only_from_loopback_and_home_networks(self) -> None:
        self.assertEqual(
            allowed_udp_senders(render_remote_conf()),
            ["127.0.0.1", "[::1]/128", "192.168.0.0/24", "[fd00:db8::]/64"],
        )

    def test_restricts_senders_before_the_udp_listener_starts(self) -> None:
        lines = directive_lines(render_remote_conf())
        allowed = next(
            i for i, line in enumerate(lines) if line.startswith("$AllowedSender")
        )
        listener = lines.index("$UDPServerRun 514")
        self.assertLess(allowed, listener)

    def test_writes_remote_messages_to_the_remote_log(self) -> None:
        self.assertIn(
            'if $fromhost-ip != "127.0.0.1" then -/var/log/remote.log',
            directive_lines(render_remote_conf()),
        )

    def test_marks_the_file_as_managed(self) -> None:
        self.assertTrue(render_remote_conf().startswith("#\n# Ansible managed\n#"))

    def test_task_renders_the_template(self) -> None:
        tasks = yaml.safe_load((ROLE / "tasks" / "rsyslog.yml").read_text())
        (task,) = tasks
        self.assertEqual(
            task["ansible.builtin.template"],
            {
                "src": "10-remote.conf.j2",
                "dest": "/etc/rsyslog.d/10-remote.conf",
                "mode": "0644",
            },
        )
        self.assertEqual(task["notify"], "Restart rsyslog")
        self.assertFalse((ROLE / "files" / "10-remote.conf").exists())

    def test_template_uses_site_networks(self) -> None:
        site = yaml.safe_load(
            (REPO_ROOT / "inventory" / "group_vars" / "all" / "site.yml").read_text()
        )
        self.assertLessEqual(NETWORKS.keys(), site["networks"].keys())


class RemoteLogRotationTest(unittest.TestCase):
    def test_rotates_weekly_or_at_100_megabytes(self) -> None:
        directives = logrotate_directives()
        self.assertIn("weekly", directives)
        self.assertIn("maxsize 100M", directives)
        self.assertIn("rotate 4", directives)


if __name__ == "__main__":
    unittest.main()
