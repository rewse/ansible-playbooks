#!/usr/bin/env python3
"""Contract tests for the drivelens role."""

import http.client
import http.server
import json
import pathlib
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.parse
from typing import ClassVar

import jinja2
import yaml
from test_teslamate_vhost import apache_module_dir
from test_teslamate_vhost import free_port
from test_teslamate_vhost import start_apache
from test_teslamate_vhost import stop_apache

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
ROLE = REPO_ROOT / "roles" / "drivelens"
TEST_DATABASE_PASSWORD = "fake-password@/%"

VARS = {
    "ansible_managed": "Ansible managed",
    "admin_email": "admin@example.com",
    "drivelens_api_token": "token",
    "drivelens_data_dir": "/srv/drivelens",
    "drivelens_database_host": "db.example.com",
    "drivelens_database_name": "teslamate",
    "drivelens_database_password": TEST_DATABASE_PASSWORD,
    "drivelens_database_port": 5432,
    "drivelens_database_username": "drivelens",
    "drivelens_hostname": "drivelens.rewse.jp",
    "drivelens_port": 8084,
    "__drivelens_source": {"version": "v1.7.0", "commit": "abc"},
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
        self.assertEqual(
            urllib.parse.unquote(url.password or ""), TEST_DATABASE_PASSWORD
        )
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
        self.assertEqual(service["image"], "drivelens-api:v1.7.0")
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


class SourceTest(unittest.TestCase):
    def test_source_resolves_the_upstream_tag_with_the_cooldown(self):
        text = task_text("source.yml")
        self.assertIn("'github-tag:zzflsxygod/drivelens'", text)
        self.assertIn("branch='main'", text)
        self.assertIn("prerelease=false", text)
        self.assertNotIn("days=", text)

    def test_source_checks_out_the_resolved_commit(self):
        (checkout,) = [t for t in tasks("source.yml") if "ansible.builtin.git" in t]
        self.assertEqual(
            checkout["ansible.builtin.git"],
            {
                "repo": "https://github.com/zzflsxygod/drivelens.git",
                "dest": "{{ drivelens_src_dir }}",
                "version": "{{ __drivelens_source.commit }}",
                "force": True,
            },
        )
        self.assertEqual(checkout["register"], "__drivelens_git")

    def test_builders_import_the_source_first(self):
        for name in ("container.yml", "web.yml"):
            with self.subTest(name=name):
                self.assertEqual(
                    tasks(name)[0].get("ansible.builtin.import_tasks"), "source.yml"
                )

    def test_role_uses_no_prebuilt_artifacts(self):
        for path in ROLE.rglob("*"):
            if path.is_file():
                with self.subTest(path=str(path.relative_to(ROLE))):
                    text = path.read_text()
                    self.assertNotIn("drivelens-build", text)
                    self.assertNotIn("ghcr.io", text)


class ContainerBuildTest(unittest.TestCase):
    def test_container_builds_the_api_image_from_the_checkout(self):
        (build,) = [
            t
            for t in tasks("container.yml")
            if "community.docker.docker_image_build" in t
        ]
        options = build["community.docker.docker_image_build"]
        self.assertEqual(options["name"], "drivelens-api")
        self.assertEqual(options["tag"], "{{ __drivelens_source.version }}")
        self.assertEqual(options["path"], "{{ drivelens_src_dir }}/api")
        self.assertEqual(options["dockerfile"], "Dockerfile")
        self.assertEqual(options["platform"], ["linux/arm64"])
        # An image under this tag is reused, so a second run builds nothing.
        self.assertEqual(options.get("rebuild", "never"), "never")

    def test_container_provisions_its_configuration(self):
        # The container tag alone must work on a fresh host, where the env
        # file and CA bundle the compose file mounts do not exist yet.
        imports = [
            t["ansible.builtin.import_tasks"]
            for t in tasks("container.yml")
            if "ansible.builtin.import_tasks" in t
        ]
        self.assertEqual(imports, ["source.yml", "config.yml"])

    def test_env_file_updates_and_ca_bundle_restarts(self):
        config = {t["name"]: t for t in tasks("config.yml")}
        # compose up sees a changed env file but not a changed bind mount.
        self.assertEqual(
            config["config | Deploy environment file"]["notify"], "Update drivelens"
        )
        self.assertEqual(
            config["config | Download Amazon RDS CA bundle"]["notify"],
            "Restart drivelens",
        )

    def test_handlers_converge_once(self):
        handlers = {
            h["name"]: h
            for h in yaml.safe_load((ROLE / "handlers" / "main.yml").read_text())
        }
        update = handlers["Update drivelens"]["community.docker.docker_compose_v2"]
        restart = handlers["Restart drivelens"]["community.docker.docker_compose_v2"]
        self.assertEqual(update["state"], "present")
        self.assertNotIn("recreate", update)
        self.assertEqual(restart["state"], "restarted")
        self.assertNotIn("recreate", restart)
        names = list(handlers)
        self.assertLess(
            names.index("Update drivelens"), names.index("Restart drivelens")
        )

    def test_handlers_wait_for_the_project(self):
        # The config tag alone may run before the compose project exists.
        handlers = {
            h["name"]: h
            for h in yaml.safe_load((ROLE / "handlers" / "main.yml").read_text())
        }
        for name in ("Update drivelens", "Restart drivelens"):
            self.assertIn(
                "__drivelens_compose_file.stat.exists", str(handlers[name]["when"])
            )
        (stat,) = [t for t in tasks("config.yml") if "ansible.builtin.stat" in t]
        self.assertEqual(
            stat["ansible.builtin.stat"]["path"], "/etc/compose/drivelens/compose.yaml"
        )
        self.assertEqual(stat["register"], "__drivelens_compose_file")

    def test_old_images_go_only_after_the_new_api_answers(self):
        loaded = tasks("container.yml")
        names = [t["name"] for t in loaded]
        (health,) = [t for t in loaded if "ansible.builtin.uri" in t]
        self.assertEqual(
            health["ansible.builtin.uri"]["url"],
            "http://127.0.0.1:{{ drivelens_port }}/health",
        )
        self.assertIn("until", health)
        (removal,) = [
            t
            for t in loaded
            if t.get("community.docker.docker_image", {}).get("state") == "absent"
        ]
        self.assertLess(names.index(health["name"]), names.index(removal["name"]))

    def test_container_removes_images_of_other_tags(self):
        removals = [
            t
            for t in tasks("container.yml")
            if t.get("community.docker.docker_image", {}).get("state") == "absent"
        ]
        self.assertEqual(len(removals), 1)
        self.assertIn("__drivelens_source.version", str(removals[0]))


class WebBuildTest(unittest.TestCase):
    def dockerfile_lines(self) -> list[str]:
        return [
            line.strip()
            for line in (ROLE / "files" / "web.Dockerfile").read_text().splitlines()
            if line.strip() and not line.startswith("#")
        ]

    def test_dockerfile_builds_inside_node_as_an_unprivileged_user(self):
        lines = self.dockerfile_lines()
        self.assertEqual(lines[0], "ARG NODE_IMAGE")
        self.assertEqual(lines[1], "FROM ${NODE_IMAGE} AS build")
        self.assertIn("USER node", lines)
        self.assertLess(lines.index("USER node"), lines.index("RUN npm ci"))
        self.assertLess(lines.index("RUN npm ci"), lines.index("RUN npm run build:web"))
        self.assertEqual(
            lines[-2:], ["FROM scratch", "COPY --from=build /src/app/dist-web/ /"]
        )

    def test_dockerfile_passes_the_npm_cooldown(self):
        lines = self.dockerfile_lines()
        self.assertIn("ARG NPM_CONFIG_BEFORE", lines)
        self.assertIn("ENV NPM_CONFIG_BEFORE=${NPM_CONFIG_BEFORE}", lines)
        self.assertLess(
            lines.index("ENV NPM_CONFIG_BEFORE=${NPM_CONFIG_BEFORE}"),
            lines.index("RUN npm ci"),
        )

    def test_web_resolves_an_aged_node_image(self):
        text = task_text("web.yml")
        self.assertIn("'oci:docker.io/library/node'", text)
        self.assertIn(r"pattern='^24\.\d+\.\d+-bookworm-slim$'", text)
        self.assertIn("platform='linux/arm64'", text)
        self.assertNotIn("days=", text)

    def test_web_build_writes_the_release_directory(self):
        (build,) = [
            t for t in tasks("web.yml") if "community.docker.docker_image_build" in t
        ]
        options = build["community.docker.docker_image_build"]
        self.assertEqual(options["path"], "{{ drivelens_src_dir }}")
        self.assertEqual(
            options["outputs"],
            [
                {
                    "type": "local",
                    "dest": "{{ drivelens_web_dir }}/{{ __drivelens_source.version }}",
                }
            ],
        )
        self.assertEqual(
            options["args"]["NODE_IMAGE"], "{{ __drivelens_node_image.ref }}"
        )
        self.assertEqual(
            options["args"]["NPM_CONFIG_BEFORE"],
            "{{ supply_chain_cooldown_environment.NPM_CONFIG_BEFORE }}",
        )
        # Built only when the release directory has no app yet.
        self.assertIn("__drivelens_web_built.stat.exists", str(build["when"]))


class TasksTest(unittest.TestCase):
    def test_web_rejects_links_and_special_files_before_the_switch(self):
        loaded = tasks("web.yml")
        names = [t["name"] for t in loaded]
        (scan,) = [
            t
            for t in loaded
            if t.get("ansible.builtin.find", {}).get("recurse") is True
        ]
        options = scan["ansible.builtin.find"]
        self.assertEqual(
            options["paths"],
            "{{ drivelens_web_dir }}/{{ __drivelens_source.version }}",
        )
        self.assertEqual(options["file_type"], "any")
        self.assertIs(options["hidden"], True)
        (check,) = [t for t in loaded if "ansible.builtin.fail" in t]
        self.assertIn("isreg", str(check["when"]))
        self.assertIn("isdir", str(check["when"]))
        (link,) = [
            t
            for t in loaded
            if t.get("ansible.builtin.file", {}).get("state") == "link"
        ]
        self.assertLess(names.index(scan["name"]), names.index(check["name"]))
        self.assertLess(names.index(check["name"]), names.index(link["name"]))

    def test_web_release_directory_is_readable_by_apache(self):
        # Buildx creates the local export directory 0700, which Apache, running
        # as www-data, cannot enter.
        loaded = tasks("web.yml")
        names = [t["name"] for t in loaded]
        (build,) = [t for t in loaded if "community.docker.docker_image_build" in t]
        (mode,) = [
            t
            for t in loaded
            if t.get("ansible.builtin.file", {}).get("path")
            == "{{ drivelens_web_dir }}/{{ __drivelens_source.version }}"
        ]
        self.assertEqual(mode["ansible.builtin.file"]["mode"], "0755")
        self.assertEqual(mode["ansible.builtin.file"]["state"], "directory")
        self.assertGreater(names.index(mode["name"]), names.index(build["name"]))

    def test_web_switches_by_symlink(self):
        loaded = tasks("web.yml")
        names = [t["name"] for t in loaded]
        (build,) = [t for t in loaded if "community.docker.docker_image_build" in t]
        (link,) = [
            t
            for t in loaded
            if t.get("ansible.builtin.file", {}).get("state") == "link"
        ]
        self.assertLess(names.index(build["name"]), names.index(link["name"]))
        self.assertEqual(
            link["ansible.builtin.file"]["dest"], "{{ drivelens_web_dir }}/current"
        )
        # Relative, so the link stays valid if the data directory moves.
        self.assertEqual(
            link["ansible.builtin.file"]["src"], "{{ __drivelens_source.version }}"
        )

    def test_web_removes_other_versions(self):
        loaded = tasks("web.yml")
        names = [t["name"] for t in loaded]
        (link,) = [
            t
            for t in loaded
            if t.get("ansible.builtin.file", {}).get("state") == "link"
        ]
        removals = [
            t
            for t in loaded
            if t.get("ansible.builtin.file", {}).get("state") == "absent"
        ]
        self.assertTrue(removals)
        for removal in removals:
            self.assertGreater(names.index(removal["name"]), names.index(link["name"]))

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
                ("web.yml", ["drivelens_web", "update"]),
                ("apache.yml", ["drivelens_apache"]),
                ("fail2ban.yml", ["drivelens_fail2ban"]),
            ],
        )

    def test_playbook_runs_the_role_among_services(self):
        play = yaml.safe_load((REPO_ROOT / "home-primary.yml").read_text())
        roles = [entry["role"] for entry in play[0]["roles"]]
        index = roles.index("drivelens")
        self.assertEqual(roles[index - 1 : index + 2][0], "docker")
        self.assertEqual(roles[index + 1], "enecoq_data_fetcher")


SPEC_POLICY = {
    "default-src": ["'self'"],
    "connect-src": [
        "'self'",
        "https://tiles.openfreemap.org",
        "https://tile.openstreetmap.org",
    ],
    "img-src": [
        "'self'",
        "data:",
        "blob:",
        "https://tiles.openfreemap.org",
        "https://tile.openstreetmap.org",
    ],
    "style-src": ["'self'", "'unsafe-inline'"],
    "script-src": ["'self'"],
    "font-src": ["'self'", "data:"],
    "worker-src": ["'self'", "blob:"],
    "child-src": ["'self'", "blob:"],
    "manifest-src": ["'self'"],
    "frame-ancestors": ["'none'"],
    "base-uri": ["'self'"],
    "form-action": ["'none'"],
}


def vhost(web_dir: str = "/srv/drivelens/web", port: int = 8084) -> str:
    return render(
        "drivelens.rewse.jp.conf.j2", drivelens_web_dir=web_dir, drivelens_port=port
    )


def always_headers(text: str) -> dict[str, str]:
    return dict(re.findall(r'(?m)^\s*Header always set (\S+) "([^"]*)"\s*$', text))


class VhostTest(unittest.TestCase):
    def test_vhost_drops_client_address_headers(self):
        # The API takes the client address from CF-Connecting-IP, then the
        # right-most X-Forwarded-For entry, then X-Real-IP. The unsets run in
        # fixups, after mod_remoteip restores the address CloudFront saw and
        # before mod_proxy appends it.
        text = vhost()
        for header in (
            "CF-Connecting-IP",
            "X-Forwarded-For",
            "X-Forwarded-Host",
            "X-Real-IP",
        ):
            with self.subTest(header=header):
                self.assertRegex(text, rf"(?m)^\s*RequestHeader unset {header}$")
                self.assertNotRegex(
                    text, rf"(?m)^\s*RequestHeader unset {header} early"
                )

    def test_policy_matches_the_spec(self):
        policy = always_headers(vhost())["Content-Security-Policy"]
        directives = {
            part.split()[0]: part.split()[1:]
            for part in (piece.strip() for piece in policy.split(";"))
            if part
        }
        self.assertEqual(directives, SPEC_POLICY)

    def test_security_headers(self):
        headers = always_headers(vhost())
        self.assertEqual(headers["Strict-Transport-Security"], "max-age=31536000")
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(headers["Referrer-Policy"], "no-referrer")
        self.assertEqual(
            headers["Permissions-Policy"],
            "camera=(), microphone=(), geolocation=(), payment=()",
        )
        self.assertEqual(headers["X-Frame-Options"], "DENY")
        # A prefetch carries data in DNS labels past connect-src.
        self.assertEqual(headers["X-DNS-Prefetch-Control"], "off")

    def test_only_api_and_health_reach_the_api(self):
        self.assertEqual(
            re.findall(r"(?m)^\s*ProxyPass\s+(\S+)\s+(\S+)\s*$", vhost()),
            [
                ("/api/", "http://127.0.0.1:8084/api/"),
                ("/health", "http://127.0.0.1:8084/health"),
            ],
        )

    def test_serves_the_current_release(self):
        self.assertRegex(
            vhost(), r"(?m)^\s*DocumentRoot /srv/drivelens/web/current\s*$"
        )

    def test_apache_modules_are_enabled(self):
        text = task_text("apache.yml")
        for module in ("headers", "proxy", "proxy_http", "rewrite"):
            self.assertRegex(text, rf"(?m)^\s*- {module}\s*$")


class VhostLiveTest(unittest.TestCase):
    """Serves the vhost with a local Apache, when one is installed."""

    server: ClassVar[subprocess.Popen[str]]
    backend: ClassVar[http.server.HTTPServer]
    seen: ClassVar[list[tuple[str, str, dict[str, str]]]]
    port: ClassVar[int]

    @classmethod
    def setUpClass(cls):
        cls.root = pathlib.Path(tempfile.mkdtemp(prefix="drivelens-vhost."))
        cls.addClassCleanup(shutil.rmtree, cls.root)
        release = cls.root / "web" / "v1.7.0"
        (release / "assets").mkdir(parents=True)
        (release / "index.html").write_text("<!doctype html>app")
        (release / "assets" / "app.js").write_text("console.log(1)")
        (release / "sw.js").write_text("self")
        (release / "manifest.webmanifest").write_text("{}")
        (cls.root / "web" / "current").symlink_to("v1.7.0")
        # The server-wide redirect of roles/httpd, copied so that a sandboxed
        # Apache can read it.
        shutil.copy(
            REPO_ROOT / "roles" / "httpd" / "files" / "01-blog-redirect.conf",
            cls.root / "blog-redirect.conf",
        )

        seen: list[tuple[str, str, dict[str, str]]] = []
        cls.seen = seen

        class Backend(http.server.BaseHTTPRequestHandler):
            def answer(self):
                seen.append((self.command, self.path, dict(self.headers.items())))
                self.send_response(404)
                self.send_header("Content-Type", "text/plain")
                self.end_headers()
                self.wfile.write(b"backend")

            do_GET = do_POST = answer

            def log_message(self, format, *args):
                pass

        cls.backend = http.server.HTTPServer(("127.0.0.1", 0), Backend)
        threading.Thread(target=cls.backend.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.backend.shutdown)

        module_dir = apache_module_dir()
        if module_dir is None:
            raise unittest.SkipTest("no Apache proxy modules found")
        cls.port = free_port()
        cls.server = start_apache(
            cls.root,
            vhost(str(cls.root / "web"), cls.backend.server_address[1]),
            cls.port,
            tuple(
                f"LoadModule {name}_module {module_dir}/mod_{name}.so"
                for name in ("alias", "dir", "mime")
            )
            + (
                "TypesConfig /dev/null",
                f"Include {cls.root / 'blog-redirect.conf'}",
            ),
        )
        cls.addClassCleanup(stop_apache, cls.server)

    def request(self, method: str, path: str, headers: dict[str, str] | None = None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request(method, path, headers=headers or {})
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def test_root_serves_the_app_despite_the_blog_redirect(self):
        # roles/httpd redirects / on every vhost to the blog; this vhost has to
        # map / to the app before mod_alias sees it.
        status, headers, body = self.request("GET", "/")
        self.assertEqual(status, 200, headers)
        self.assertEqual(body, b"<!doctype html>app")

    def test_app_routes_fall_back_to_the_app(self):
        status, headers, body = self.request("GET", "/drives/123")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"<!doctype html>app")
        self.assertEqual(headers["Cache-Control"], "no-cache")

    def test_missing_api_paths_stay_with_the_api(self):
        status, _, body = self.request("GET", "/api/missing")
        self.assertEqual((status, body), (404, b"backend"))
        self.assertEqual(self.seen[-1][1], "/api/missing")

    def test_client_address_headers_do_not_reach_the_api(self):
        self.request(
            "GET",
            "/api/summary",
            {
                "CF-Connecting-IP": "203.0.113.1",
                "X-Forwarded-For": "203.0.113.2",
                "X-Real-IP": "203.0.113.3",
            },
        )
        received = {key.lower(): value for key, value in self.seen[-1][2].items()}
        self.assertNotIn("cf-connecting-ip", received)
        self.assertNotIn("x-real-ip", received)
        self.assertEqual(received["x-forwarded-for"], "127.0.0.1")

    def test_cache_control_follows_upstream(self):
        _, headers, _ = self.request("GET", "/assets/app.js")
        self.assertEqual(
            headers["Cache-Control"], "public, max-age=31536000, immutable"
        )
        for path in ("/", "/index.html", "/sw.js", "/manifest.webmanifest"):
            with self.subTest(path=path):
                _, headers, _ = self.request("GET", path)
                self.assertEqual(headers["Cache-Control"], "no-cache")

    def test_manifest_type(self):
        _, headers, _ = self.request("GET", "/manifest.webmanifest")
        self.assertEqual(headers["Content-Type"], "application/manifest+json")

    def test_cross_site_api_reads_are_refused(self):
        # A page elsewhere could otherwise make the browser send tokenless
        # GETs whose 401s fail2ban counts against the user's own address.
        before = len(self.seen)
        for site in ("cross-site", "same-site"):
            with self.subTest(site=site):
                status, _, _ = self.request(
                    "GET", "/api/cars", {"Sec-Fetch-Site": site}
                )
                self.assertEqual(status, 403)
        self.assertEqual(len(self.seen), before)

    def test_same_origin_api_reads_pass(self):
        status, _, body = self.request(
            "GET", "/api/cars", {"Sec-Fetch-Site": "same-origin"}
        )
        self.assertEqual((status, body), (404, b"backend"))

    def test_cross_site_api_writes_are_refused(self):
        before = len(self.seen)
        status, _, _ = self.request(
            "POST", "/api/auth/pair", {"Sec-Fetch-Site": "cross-site"}
        )
        self.assertEqual(status, 403)
        self.assertEqual(len(self.seen), before)


if __name__ == "__main__":
    unittest.main()
