#!/usr/bin/env python3
"""Contract tests for the mailboxd role."""

import configparser
import pathlib
import re
import unittest

import jinja2
import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
ROLE = REPO_ROOT / "roles" / "mailboxd"

MAILBOXES = [
    {
        "name": "alice",
        "address": "alice@example.com",
        "password": "alice-password",
        "token": "alice-token",
    },
    {
        "name": "bob",
        "address": "bob@example.com",
        "password": "bob-password",
        "token": "bob-token",
    },
]


def role_vars() -> dict:
    return yaml.safe_load((ROLE / "vars" / "main.yml").read_text())


def render(name: str, **overrides) -> str:
    environment = jinja2.Environment(
        loader=jinja2.FileSystemLoader(ROLE / "templates"),
        undefined=jinja2.StrictUndefined,
    )
    environment.filters["comment"] = lambda text: f"#\n# {text}\n#"
    environment.filters["regex_escape"] = re.escape
    context = {
        "__mailboxd_mailboxes": MAILBOXES,
        "ansible_managed": "Ansible managed",
        "mailboxd_trusted_authserv_id": "",
    }
    context.update(
        (key, value) for key, value in role_vars().items() if isinstance(value, int)
    )
    context.update(
        (key, value)
        for key, value in role_vars().items()
        if isinstance(value, str) and "{{" not in value
    )
    context.update(overrides)
    return environment.get_template(name).render(**context)


def task_named(file: str, name: str) -> dict:
    tasks = yaml.safe_load((ROLE / "tasks" / file).read_text())
    return next(task for task in tasks if task["name"] == name)


def handlers() -> list:
    return yaml.safe_load((ROLE / "handlers" / "main.yml").read_text())


def handler_named(name: str) -> dict:
    return next(handler for handler in handlers() if handler["name"] == name)


class MailboxdConfigTest(unittest.TestCase):
    def test_every_token_is_limited_to_its_own_mailbox(self):
        tokens = yaml.safe_load(render("config.yaml.j2"))["auth"]["tokens"]
        self.assertEqual([t["mailboxes"] for t in tokens], [["alice"], ["bob"]])
        for token in tokens:
            self.assertIsInstance(token, dict)
            self.assertEqual(token["scopes"], ["read", "draft", "organize"])

    def test_sending_cannot_reach_a_server(self):
        config = yaml.safe_load(render("config.yaml.j2"))
        self.assertIs(config["send_guard"]["dry_run"], True)
        for mailbox in config["mailboxes"]:
            self.assertEqual(mailbox["smtp"]["host"], "smtp.invalid")
            self.assertNotIn("${", mailbox["smtp"]["password"])

    def test_imap_points_at_sakura_over_tls(self):
        imap = yaml.safe_load(render("config.yaml.j2"))["mailboxes"][0]["imap"]
        self.assertEqual(
            (imap["host"], imap["port"], imap["tls"]),
            ("rewse.sakura.ne.jp", 993, "ssl"),
        )
        self.assertEqual(imap["username"], "alice@example.com")
        self.assertEqual(imap["password"], "${MAILBOXD_PASSWORD_ALICE}")

    def test_config_holds_no_secret(self):
        text = render("config.yaml.j2")
        for mailbox in MAILBOXES:
            with self.subTest(mailbox=mailbox["name"]):
                self.assertNotIn(mailbox["password"], text)
                self.assertNotIn(mailbox["token"], text)

    def test_env_file_carries_the_secrets(self):
        lines = [
            line
            for line in render("env.j2").splitlines()
            if line and not line.startswith("#")
        ]
        env = dict(line.split("=", 1) for line in lines)
        self.assertEqual(env["MAILBOXD_TOKEN_ALICE"], "alice-token")
        self.assertEqual(env["MAILBOXD_PASSWORD_BOB"], "bob-password")

    def test_env_names_fold_hyphens_into_underscores(self):
        mailbox = dict(MAILBOXES[0], name="jo-ann")
        config = yaml.safe_load(
            render("config.yaml.j2", __mailboxd_mailboxes=[mailbox])
        )
        self.assertEqual(
            config["auth"]["tokens"][0]["token"], "${MAILBOXD_TOKEN_JO_ANN}"
        )
        self.assertIn(
            "MAILBOXD_TOKEN_JO_ANN=alice-token",
            render("env.j2", __mailboxd_mailboxes=[mailbox]).splitlines(),
        )

    def test_trusted_authserv_id_is_omitted_until_known(self):
        self.assertNotIn(
            "trusted_authserv_id", yaml.safe_load(render("config.yaml.j2"))["auth"]
        )
        config = yaml.safe_load(
            render("config.yaml.j2", mailboxd_trusted_authserv_id="mx.example.com")
        )
        self.assertEqual(config["auth"]["trusted_authserv_id"], "mx.example.com")

    def test_env_file_is_root_only_and_updates_the_container(self):
        task = task_named("config.yml", "config | Deploy environment file")
        template = task["ansible.builtin.template"]
        # Not .env, which Compose also parses for interpolation and whose
        # parse errors print the offending value.
        self.assertEqual(template["dest"], "/etc/compose/mailboxd/credentials.env")
        self.assertEqual(template["mode"], "0600")
        self.assertEqual(task["notify"], "Update mailboxd")
        self.assertTrue(task["no_log"])

    def test_config_change_restarts_the_container(self):
        # The configuration is bind-mounted, so Compose sees no change in it.
        task = task_named("config.yml", "config | Deploy configuration file")
        self.assertEqual(task["notify"], "Restart mailboxd")

    def test_update_handler_converges_without_forcing(self):
        # compose up recreates the container only when its env file or compose
        # file changed, so it does nothing after the start task applied them.
        compose = handler_named("Update mailboxd")["community.docker.docker_compose_v2"]
        self.assertEqual(compose["state"], "present")
        self.assertNotIn("recreate", compose)
        self.assertIs(compose["wait"], True)
        self.assertEqual(compose["wait_timeout"], 120)

    def test_restart_handler_recreates_and_waits(self):
        # wait applies to compose up only, so the restart is a forced up.
        compose = handler_named("Restart mailboxd")[
            "community.docker.docker_compose_v2"
        ]
        self.assertEqual(compose["state"], "present")
        self.assertEqual(compose["recreate"], "always")
        self.assertIs(compose["wait"], True)
        self.assertEqual(compose["wait_timeout"], 120)

    def test_update_runs_before_restart(self):
        names = [handler["name"] for handler in handlers()]
        self.assertLess(names.index("Update mailboxd"), names.index("Restart mailboxd"))
        self.assertNotIn("Recreate mailboxd", names)


IMAGE = {"ref": "psyb0t/mailbox:v0.8.0@sha256:0"}


def compose() -> dict:
    return yaml.safe_load(render("compose.yaml.j2", __mailboxd_image=IMAGE))


def main_imports() -> dict:
    return {
        task["ansible.builtin.import_tasks"]: task["tags"]
        for task in yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
    }


class MailboxdContainerTest(unittest.TestCase):
    def test_container_listens_on_loopback_only(self):
        self.assertEqual(
            compose()["services"]["mailboxd"]["ports"], ["127.0.0.1:8083:8000"]
        )

    def test_container_runs_the_pinned_image(self):
        self.assertEqual(compose()["services"]["mailboxd"]["image"], IMAGE["ref"])
        self.assertEqual(compose()["name"], "mailboxd")

    def test_container_keeps_the_upstream_hardening(self):
        service = compose()["services"]["mailboxd"]
        self.assertIs(service["read_only"], True)
        self.assertEqual(service["cap_drop"], ["ALL"])
        self.assertIn("no-new-privileges:true", service["security_opt"])
        self.assertIn("healthcheck", service)

    def test_container_reads_secrets_from_the_env_file_only(self):
        service = compose()["services"]["mailboxd"]
        # Raw, so a password with $ or quotes reaches the container unchanged
        # rather than being interpolated by Compose.
        self.assertEqual(
            service["env_file"], [{"path": "credentials.env", "format": "raw"}]
        )
        self.assertIn(
            "/etc/compose/mailboxd/config.yaml:/etc/mailboxd/config.yaml:ro",
            service["volumes"],
        )
        self.assertIn("/srv/mailboxd:/var/lib/mailboxd", service["volumes"])

    def test_no_watcher_is_deployed(self):
        self.assertEqual(list(compose()["services"]), ["mailboxd"])

    def test_image_is_an_aged_release_tag(self):
        task = task_named("container.yml", "container | Resolve aged image")
        expression = task["ansible.builtin.set_fact"]["__mailboxd_image"]
        self.assertIn("oci:psyb0t/mailbox", expression)
        self.assertIn(r"^v\d+\.\d+\.\d+$", expression)

    def test_compose_change_is_applied_by_the_start_task(self):
        task = task_named("container.yml", "container | Deploy compose file")
        self.assertNotIn("notify", task)

    def test_legacy_env_file_is_removed_before_the_start(self):
        # Compose would still parse a leftover .env when the container starts.
        names = [
            task["name"]
            for task in yaml.safe_load((ROLE / "tasks" / "container.yml").read_text())
        ]
        task = task_named("container.yml", "container | Remove legacy environment file")
        self.assertEqual(
            task["ansible.builtin.file"],
            {"path": "/etc/compose/mailboxd/.env", "state": "absent"},
        )
        self.assertLess(
            names.index("container | Deploy compose file"),
            names.index("container | Remove legacy environment file"),
        )
        self.assertLess(
            names.index("container | Remove legacy environment file"),
            names.index("container | Start container"),
        )

    def test_container_component_stages_the_credentials(self):
        # The compose file names credentials.env and the next task removes the
        # old .env, so the container or update tag alone has to write it first.
        tasks = yaml.safe_load((ROLE / "tasks" / "container.yml").read_text())
        self.assertEqual(tasks[0].get("ansible.builtin.import_tasks"), "config.yml")

    def test_check_mode_skips_the_start_while_the_legacy_file_remains(self):
        # Check mode does not delete the old .env, which Compose would parse.
        removal = task_named(
            "container.yml", "container | Remove legacy environment file"
        )
        self.assertEqual(removal["register"], "__mailboxd_legacy_env")
        condition = (
            "ansible_check_mode and (__mailboxd_compose is changed"
            " or __mailboxd_legacy_env is changed)"
        )
        report = task_named(
            "container.yml", "container | Report skipped start in check mode"
        )
        self.assertEqual(report["when"], condition)
        start = task_named("container.yml", "container | Start container")
        self.assertEqual(start["when"], f"not ({condition})")

    def test_container_component_is_an_update(self):
        imports = main_imports()
        self.assertEqual(list(imports)[:2], ["config.yml", "container.yml"])
        self.assertEqual(imports["container.yml"], ["mailboxd_container", "update"])


HOSTNAME = "mail-mcp.rewse.jp"


def access_line(vhost: str, request: str, status: int) -> str:
    # A vhost_combined line as fail2ban sees it, with the timestamp removed. It
    # ends with %U, here the request's path without its query string.
    path = request.split()[1].partition("?")[0]
    return (
        f'{vhost}:443 203.0.113.7 - - [] "{request} HTTP/1.1" {status} 28 "-" '
        f'"curl" 512 "{path}"'
    )


def matches(line: str) -> bool:
    failregex = next(
        entry
        for entry in render("fail2ban-filter.conf.j2").splitlines()
        if entry.startswith("failregex = ")
    )
    regex = re.compile(
        failregex.removeprefix("failregex = ").replace("<HOST>", r"(?P<host>\S+)")
    )
    match = regex.search(line)
    return match is not None and match["host"] == "203.0.113.7"


def jail_section() -> configparser.SectionProxy:
    parser = configparser.ConfigParser(interpolation=None)
    lines = [
        line
        for line in render("fail2ban-jail.conf.j2").splitlines()
        if not line.lstrip().startswith("#")
    ]
    parser.read_string("\n".join(lines))
    return parser["mailboxd"]


class MailboxdApacheTest(unittest.TestCase):
    def test_vhost_proxies_to_loopback_and_streams(self):
        lines = [
            line.strip() for line in render("mail-mcp.rewse.jp.conf.j2").splitlines()
        ]
        for expected in (
            "ServerName mail-mcp.rewse.jp",
            "ProxyPreserveHost on",
            "ProxyPass / http://127.0.0.1:8083/ flushpackets=on",
            "ProxyPassReverse / http://127.0.0.1:8083/",
            "SSLCertificateFile /etc/letsencrypt/live/rewse.jp/fullchain.pem",
        ):
            with self.subTest(line=expected):
                self.assertIn(expected, lines)

    def test_vhost_is_open_to_any_address(self):
        self.assertNotIn("Require ip", render("mail-mcp.rewse.jp.conf.j2"))

    def test_vhost_denies_every_path_but_mcp_and_health(self):
        # mailboxd answers a wrong token with 401 on its whole REST API, but
        # the jail counts only /mcp, so the other paths must not reach it.
        text = render("mail-mcp.rewse.jp.conf.j2")
        match = re.search(
            r'<LocationMatch "(?P<pattern>[^"]+)">\s*Require all denied\s*</LocationMatch>',
            text,
        )
        self.assertIsNotNone(match)
        assert match is not None
        denied = re.compile(match["pattern"])
        for path in (
            "/mailboxes",
            "/messages/1",
            "/mcpx",
            "/healthz",
            "/.well-known/x",
            "/",
        ):
            with self.subTest(path=path):
                self.assertIsNotNone(denied.match(path))
        for path in ("/mcp", "/mcp/", "/health"):
            with self.subTest(path=path):
                self.assertIsNone(denied.match(path))

    def test_role_depends_on_fail2ban_and_httpd(self):
        meta = yaml.safe_load((ROLE / "meta" / "main.yml").read_text())
        self.assertEqual(
            [d["role"] for d in meta["dependencies"]], ["fail2ban", "httpd"]
        )

    def test_components_are_imported_in_order(self):
        imports = main_imports()
        self.assertEqual(
            list(imports), ["config.yml", "container.yml", "apache.yml", "fail2ban.yml"]
        )
        self.assertEqual(imports["apache.yml"], ["mailboxd_apache"])
        self.assertEqual(imports["fail2ban.yml"], ["mailboxd_fail2ban"])


class MailboxdFail2banTest(unittest.TestCase):
    def test_filter_matches_rejected_mcp_calls(self):
        for request in ("POST /mcp", "POST /mcp/", "GET /mcp", "DELETE /mcp"):
            with self.subTest(request=request):
                self.assertTrue(matches(access_line(HOSTNAME, request, 401)))

    def test_filter_ignores_metadata_success_and_other_vhosts(self):
        for line in (
            # OAuth discovery, which a client may read before it sends a token.
            access_line(HOSTNAME, "GET /.well-known/oauth-protected-resource", 401),
            access_line(HOSTNAME, "POST /mcp", 200),
            access_line(HOSTNAME, "GET /health", 200),
            access_line(HOSTNAME, "GET /mcpx", 401),
            access_line("zabbix-mcp.rewse.jp", "POST /mcp", 401),
        ):
            with self.subTest(line=line):
                self.assertFalse(matches(line))

    def test_jail_reads_the_vhost_log(self):
        jail = jail_section()
        self.assertEqual(jail["enabled"], "true")
        self.assertEqual(jail["backend"], "auto")
        self.assertEqual(jail["filter"], "mailboxd")
        self.assertEqual(jail["logpath"], "/var/log/apache2/other_vhosts_access.log")


class MailboxdPlaybookTest(unittest.TestCase):
    def test_role_runs_on_the_home_primary(self):
        plays = yaml.safe_load((REPO_ROOT / "home-primary.yml").read_text())
        roles = [entry["role"] for play in plays for entry in play.get("roles", [])]
        self.assertIn("mailboxd", roles)
        self.assertLess(roles.index("litellm"), roles.index("mailboxd"))
        self.assertLess(roles.index("mailboxd"), roles.index("matterjs_server"))


if __name__ == "__main__":
    unittest.main()
