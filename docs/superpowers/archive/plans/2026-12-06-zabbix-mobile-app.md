# Zabbix 公式モバイルアプリへの移行 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** fox に Zabbix bridge adapter を入れて公式モバイルアプリへ障害と復旧をプッシュし、`zabbix.rewse.jp` の外部公開を閉じて IntelliTrend Mobile を廃止する。

**Architecture:** 新しいロール `zabbix_bridge_adapter` が adapter を入れ、`90-local.conf` で設定し、EULA の同意とサービスを管理する。zabbix_server は `EnableMobileDevices` と `BridgeAdapterURL` でループバックの adapter を指す。Push メディアタイプ、端末用ユーザー、Push 用アクションは Zabbix API（zabbix-mcp の mcporter ツール）で作る。最後に `zabbix.rewse.jp` の vhost を既定 vhost と同じ接続元に限り、security-findings のペンテストと IntelliTrend Mobile の設定を消す。

**Tech Stack:** Ansible（ansible-core）、Apache 2.4、Zabbix 8.0（zabbix-bridge-adapter 8.0.0）、Python unittest（pytest で実行）、mcporter（zabbix MCP）。

**Spec:** `docs/superpowers/archive/specs/2026-12-06-zabbix-mobile-app-design.md`

## Global Constraints

- adapter は `ListenIP=127.0.0.1`、`ListenPort=10054` で待ち受ける。`ListenHealthPort` は書かない（既定 8081 が zabbix-mcp とぶつかる）。
- `BridgeAdapterURL=http://127.0.0.1:10054/rpc`、`EnableMobileDevices=1`。
- `ZabbixAPIURL=https://rewse.jp/zabbix/api_jsonrpc.php`、`ZabbixAPITLSConnect=verify_full`、`ZabbixAPITLSCAFile=/etc/ssl/certs/ca-certificates.crt`。
- `AllowedAPIMethods` はロールで書かない（パッケージの最小セットを使う）。`zabbix_bridge_adapter setup` は使わない。`50-setup.conf` と `DataDir`（`/var/lib/zabbix-bridge-adapter`）はロールで触らない。
- EULA の版は `2026-09-29`。利用者が同意を決めるまで、変数にも実機にも同意を書かない。
- `ServerId` は 1Password `ansible` 保管庫の Secret Reference で参照する。
- 系列は `zabbix_bridge_adapter_version: "8.0"` で固定し、zabbix_server と一緒に手で上げる。
- メール用アクション（`Mail alert - Warning`、`Mail alert - Notification`）は変えない。
- IntelliTrend Mobile の廃止は、利用者の iPhone に障害と復旧の Push が届いたあとにだけ行う。
- 外部への書き込み（1Password、Zabbix の削除、AWS のデプロイ、push）の前に利用者に確認する。
- AGENTS.md の規約（タグ、タスク名、引用、`changed_when`、2 回目の `changed=0`、check モード）に従う。検証は `uvx --with pre-commit-uv==4.3.0 pre-commit@4.6.2 run --all-files --show-diff-on-failure` と `uv run --with pytest --with ansible-core pytest tests`。

## Review Focus

- adapter の待ち受けがループバック以外に開く。`90-local.conf` に `ListenIP=127.0.0.1` があり、`ListenHealthPort` がないことを Task 1 のテストで固定する。
- EULA に勝手に同意する。`license accept` が `zabbix_bridge_adapter_eula_version` の版でだけ、未同意のときだけ動くことを Task 1 のテストで固定する。
- check モードが失敗する、または 2 回目が `changed=0` にならない。`license status` は `check_mode: false`、`changed_when: false` で読むだけにすることを Task 1 のテストで固定する。
- `ServerId`（Secret Reference の展開結果）が差分やログに出る。`90-local.conf` のタスクが `no_log: true` であることを Task 1 のテストで固定する。
- vhost で API の制限が効かない。vhost の `<Location "/zabbix/api_jsonrpc.php">` が `/zabbix` のあとにあり、既定 vhost と同じ接続元であることを Task 3 のテストで固定する。

---

### Task 1: ロール `zabbix_bridge_adapter`

**Files:**
- Create: `roles/zabbix_bridge_adapter/vars/main.yml`
- Create: `roles/zabbix_bridge_adapter/tasks/main.yml`
- Create: `roles/zabbix_bridge_adapter/tasks/package.yml`
- Create: `roles/zabbix_bridge_adapter/tasks/license.yml`
- Create: `roles/zabbix_bridge_adapter/tasks/config.yml`
- Create: `roles/zabbix_bridge_adapter/tasks/service.yml`
- Create: `roles/zabbix_bridge_adapter/handlers/main.yml`
- Create: `roles/zabbix_bridge_adapter/templates/90-local.conf.j2`
- Modify: `home-primary.yml`（`zabbix_mcp` の前に `zabbix_bridge_adapter` を追加）
- Test: `tests/test_zabbix_bridge_adapter.py`

**Interfaces:**
- Produces: 変数 `zabbix_bridge_adapter_version: "8.0"`、`zabbix_bridge_adapter_eula_version: "2026-09-29"`、`zabbix_bridge_adapter_eula_accepted: 'EULA "{{ zabbix_bridge_adapter_eula_version }}" is accepted'`、`zabbix_bridge_adapter_server_id`（Secret Reference）、`zabbix_bridge_adapter_listen_port: 10054`、`zabbix_bridge_adapter_api_url: https://rewse.jp/zabbix/api_jsonrpc.php`。ハンドラー `Restart zabbix-bridge-adapter`。タグ `zabbix_bridge_adapter`、`zabbix_bridge_adapter_package`、`zabbix_bridge_adapter_license`、`zabbix_bridge_adapter_config`、`zabbix_bridge_adapter_service`。

- [ ] **Step 1: 利用者に EULA の同意と `ServerId` を頼む**

利用者に次を伝えて、返事を待つ。

1. fox で `zabbix_bridge_adapter license show`（パッケージ未導入なら `apt-get download zabbix-bridge-adapter` して `/tmp` に展開したバイナリで）を読み、版 `2026-09-29` に同意するかを決めてもらう。
2. *Reports > System information* の Zabbix server ID を、1Password `ansible` 保管庫の新しいアイテム（名前は `Zabbix Bridge Adapter`、フィールド `server_id`）に保存し、アイテム ID を教えてもらう。

Expected: 利用者が同意を明言し、アイテム ID を受け取る。同意しなければ計画を止める。

- [ ] **Step 2: Secret Reference を読めることを確かめる**

Run: `direnv exec . op read "op://ansible/<item-id>/server_id" | wc -c`
Expected: 値は表示せず、長さが 0 より大きい（UUID なら 37）。

- [ ] **Step 3: 失敗するテストを書く**

`tests/test_zabbix_bridge_adapter.py` に次のテストを書く。

```python
#!/usr/bin/env python3
"""Contract tests for the zabbix_bridge_adapter role."""

import pathlib
import re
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
        "zabbix_bridge_adapter_listen_port": variables["zabbix_bridge_adapter_listen_port"],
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
        self.assertEqual(imports, [
            ("package.yml", ["zabbix_bridge_adapter_package"]),
            ("license.yml", ["zabbix_bridge_adapter_license"]),
            ("config.yml", ["zabbix_bridge_adapter_config"]),
            ("service.yml", ["zabbix_bridge_adapter_service"]),
        ])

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
            role_vars()["zabbix_bridge_adapter_version"], server["zabbix_server_version"]
        )

    def test_package_installs_the_adapter_from_the_series_repository(self):
        tasks = tasks_by_name("package.yml")
        deb = tasks["package | Install zabbix-release package"]["ansible.builtin.apt"]["deb"]
        server_deb = load_yaml(
            REPO_ROOT / "roles" / "zabbix_server" / "tasks" / "package.yml"
        )[0]["ansible.builtin.apt"]["deb"]
        self.assertEqual(
            deb, server_deb.replace("zabbix_server_version", "zabbix_bridge_adapter_version")
        )
        apt = tasks["package | Install package"]["ansible.builtin.apt"]
        self.assertEqual(apt["name"], "zabbix-bridge-adapter")
        self.assertIs(apt["update_cache"], True)


class ZabbixBridgeAdapterLicenseTest(unittest.TestCase):
    def test_status_is_read_without_changes(self):
        task = tasks_by_name("license.yml")["license | Read EULA status"]
        self.assertEqual(
            task["ansible.builtin.command"]["argv"],
            ["zabbix_bridge_adapter", "-c", CONF, "license", "status"],
        )
        self.assertEqual(task["become_user"], "zabbix-bridge-adapter")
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
            ["zabbix_bridge_adapter", "-c", CONF, "license", "accept",
             "--non-interactive", "--version", "{{ zabbix_bridge_adapter_eula_version }}"],
        )
        self.assertEqual(task["become_user"], "zabbix-bridge-adapter")
        self.assertEqual(
            task["when"],
            "zabbix_bridge_adapter_eula_accepted not in __zabbix_bridge_adapter_license.stdout",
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
        ):
            with self.subTest(line=expected):
                self.assertIn(expected, lines)

    def test_local_config_leaves_health_port_and_methods_alone(self):
        text = render("90-local.conf.j2")
        self.assertNotRegex(text, r"(?m)^ListenHealthPort=")
        self.assertNotRegex(text, r"(?m)^AllowedAPIMethods=")

    def test_local_config_task_hides_the_server_id(self):
        task = tasks_by_name("config.yml")["config | Deploy local config"]
        template = task["ansible.builtin.template"]
        self.assertEqual(template["src"], "90-local.conf.j2")
        self.assertEqual(template["dest"], "/etc/zabbix/zabbix_bridge_adapter.d/90-local.conf")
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
```

- [ ] **Step 4: テストが失敗することを確かめる**

Run: `uv run --with pytest --with ansible-core pytest tests/test_zabbix_bridge_adapter.py -q`
Expected: FAIL（`roles/zabbix_bridge_adapter` がなく FileNotFoundError）

- [ ] **Step 5: ロールを実装する**

- `vars/main.yml`: Interfaces の変数を名前順に置く。`zabbix_bridge_adapter_version` には zabbix_agent と同じ固定理由のコメント（zabbix_server と一緒に手で上げる）、`zabbix_bridge_adapter_eula_version` には「利用者が同意した版」、`zabbix_bridge_adapter_eula_accepted` には「`license status` が同意済みのときに出す行」とコメントを付ける。`zabbix_bridge_adapter_server_id` は `"{{ lookup('pipe', 'op read \"op://ansible/<item-id>/server_id\"') }}"`。
- `package.yml`: `package | Install zabbix-release package`（zabbix_server と同じ deb URL で変数名だけ替える。`retries`/`delay`/`until` も同じ）、`package | Install package`。
- `license.yml`: `license | Read EULA status`、`license | Accept EULA`（どちらも `ansible.builtin.command` の `argv`、`become_user: zabbix-bridge-adapter`）。`command` を使う理由（EULA の同意を扱うモジュールがない）と、同意の記録がサービスユーザーの持ち物になるので同じユーザーで実行する旨をコメントに書く。
- `config.yml`: `config | Deploy local config`。
- `service.yml`: `service | Enable and start service`。
- `templates/90-local.conf.j2`: 先頭に `{{ ansible_managed | comment }}`。キーを書く順は Step 3 の順。`ListenHealthPort` を書かない理由（未指定ならヘルスサービスが起動せず、既定の 8081 は zabbix-mcp が使う）をコメントに書く。
- `handlers/main.yml`: `Restart zabbix-bridge-adapter`。
- `home-primary.yml`: `zabbix_mcp` の前に `- role: zabbix_bridge_adapter`（tags `zabbix_bridge_adapter`）。

- [ ] **Step 6: テストが通ることを確かめる**

Run: `uv run --with pytest --with ansible-core pytest tests/test_zabbix_bridge_adapter.py -q`
Expected: PASS

- [ ] **Step 7: lint を通す**

Run: `git add -A roles/zabbix_bridge_adapter tests/test_zabbix_bridge_adapter.py && uvx --with pre-commit-uv==4.3.0 pre-commit@4.6.2 run --all-files --show-diff-on-failure`
Expected: すべて Passed

- [ ] **Step 8: コミットする**

```bash
git add home-primary.yml roles/zabbix_bridge_adapter tests/test_zabbix_bridge_adapter.py
git commit -m "feat(zabbix_bridge_adapter): add the Zabbix bridge adapter role"
```

### Task 2: zabbix_server から adapter を使う

**Files:**
- Modify: `roles/zabbix_server/vars/main.yml`（`zabbix_server_bridge_adapter_url` を追加）
- Modify: `roles/zabbix_server/tasks/server.yml`（`Set EnableMobileDevices`、`Set BridgeAdapterURL` を `Set Fping6Location` のあと、`Remove AllowUnsupportedDBVersions` の前に追加）
- Test: `tests/test_zabbix_server.py`

**Interfaces:**
- Consumes: `zabbix_bridge_adapter_listen_port`（Task 1、テストでの照合だけ）
- Produces: `zabbix_server_bridge_adapter_url: http://127.0.0.1:10054/rpc`

- [ ] **Step 1: 失敗するテストを書く**

```python
class MobileDevicesTest(unittest.TestCase):
    def test_server_enables_mobile_devices_through_the_local_adapter(self):
        tasks = tasks_by_name(ROLE / "tasks" / "server.yml")
        expected = {
            "server | Set EnableMobileDevices": "EnableMobileDevices=1",
            "server | Set BridgeAdapterURL": "BridgeAdapterURL={{ zabbix_server_bridge_adapter_url }}",
        }
        for name, line in expected.items():
            with self.subTest(name=name):
                key = line.split("=", 1)[0]
                lineinfile = tasks[name]["ansible.builtin.lineinfile"]
                self.assertEqual(lineinfile["dest"], "/etc/zabbix/zabbix_server.conf")
                self.assertEqual(lineinfile["line"], line)
                self.assertEqual(lineinfile["regexp"], f"^{key}=")
                self.assertEqual(lineinfile["insertafter"], f"^# {key}=")
                self.assertEqual(tasks[name]["notify"], "Restart zabbix-server")
        names = list(tasks)
        self.assertEqual(names[-1], "server | Remove AllowUnsupportedDBVersions")

    def test_bridge_adapter_url_matches_the_adapter_listener(self):
        url = load_yaml(ROLE / "vars" / "main.yml")["zabbix_server_bridge_adapter_url"]
        port = load_yaml(ROLES / "zabbix_bridge_adapter" / "vars" / "main.yml")[
            "zabbix_bridge_adapter_listen_port"
        ]
        self.assertEqual(url, f"http://127.0.0.1:{port}/rpc")
```

- [ ] **Step 2: テストが失敗することを確かめる**

Run: `uv run --with pytest --with ansible-core pytest tests/test_zabbix_server.py -q`
Expected: FAIL（KeyError: `server | Set EnableMobileDevices`）

- [ ] **Step 3: 変数と 2 つの `lineinfile` タスクを実装する**

`zabbix_server_bridge_adapter_url` の上に、adapter が同じホストのループバックで待ち受けるので TLS を使わない旨のコメントを書く。

- [ ] **Step 4: テストが通ることを確かめる**

Run: `uv run --with pytest --with ansible-core pytest tests/test_zabbix_server.py -q`
Expected: PASS

- [ ] **Step 5: コミットする**

```bash
git add roles/zabbix_server/vars/main.yml roles/zabbix_server/tasks/server.yml tests/test_zabbix_server.py
git commit -m "feat(zabbix_server): send mobile app traffic through the bridge adapter"
```

### Task 3: fox に適用して登録を確かめる

**Files:** なし（運用）

**Interfaces:**
- Consumes: Task 1 のタグ、Task 2 のタスク

- [ ] **Step 1: check モードを流す**

Run（worktree で）: `direnv exec /Volumes/ExternalHD/git/ansible-playbooks ansible-playbook home-primary.yml --tags zabbix_bridge_adapter,zabbix_server_server --check --diff`
Expected: 終了コード 0、`failed=0`。`license | Accept EULA` と service は skip、`90-local.conf` は `no_log` で中身が出ない。

- [ ] **Step 2: 適用する**

Run: `direnv exec /Volumes/ExternalHD/git/ansible-playbooks ansible-playbook home-primary.yml --tags zabbix_bridge_adapter,zabbix_server_server`
Expected: 終了コード 0、`failed=0`。

- [ ] **Step 3: 待ち受けと登録を確かめる**

Run: `ssh fox.rewse.jp 'sudo ss -ltnp | grep -E ":(8081|10054) "; sudo -u zabbix-bridge-adapter zabbix_bridge_adapter -c /etc/zabbix/zabbix_bridge_adapter.conf license status; sudo grep -E "enrolled|access token" /var/log/zabbix-bridge-adapter/zabbix_bridge_adapter.log | tail -5'`
Expected: `127.0.0.1:10054` が zabbix_bridge_adapter、`127.0.0.1:8081` が zabbix-mcp-serv。`EULA "2026-09-29" is accepted`。ログに `enrolled` が出て、`Failed to request Bridge Server access token` が出ない。

- [ ] **Step 4: 2 回目が `changed=0` であることを確かめる**

Run: Step 2 と同じコマンド
Expected: `changed=0`

### Task 4: Push の受け口を Zabbix に作り、iPhone で受け取る

**Files:** なし（Zabbix API と UI）

すべて `mcporter call zabbix.<tool>` で行う。作る前に同名のものがないか `*_get` で確かめ、あれば作らずに使う。

- [ ] **Step 1: Push メディアタイプを確かめる**

Run: `mcporter call zabbix.mediatype_get output='["name","type","status"]' --output json`
Expected: 8.0 の Push 型（`type` が Push）のメディアタイプがある。`status` が無効なら `mediatype_update` で有効にする。なければ `mediatype_create` で `name: "Push notification"`、Push 型、既定のメッセージテンプレートで作る。

- [ ] **Step 2: 端末用のロール、グループ、ユーザーを作る**

- `role_create`: `name: "Zabbix mobile"`、`type: 1`（User）。`rules` は spec の最小権限。UI、サービス、モジュールはすべてなし、`api.access: 0`、アクションは `acknowledge_problems`、`add_problem_comments`、`change_severity`、`suppress_problems`、`close_problems` だけ有効。8.0 の Devices 権限（端末の利用）を有効にする。正確なキー名は `role_get` で既存ロールの `rules` を見て合わせる。
- `usergroup_create`: `name: "Zabbix mobile"`、`gui_access: 3`（無効）、`hostgroup_rights` に全ホストグループの読み取り（`permission: 2`）。
- `user_create`: `username: "zabbix-mobile"`、ランダムなパスワード（1Password に保存しない。ログインに使わないため）、上のロールとグループ。

Expected: 3 つの ID が返る。

- [ ] **Step 3: Push 用アクションを作る**

`action_create`: `name: "Push - Mobile app"`、`eventsource: 0`、条件なし、`esc_period: "1h"`、`operations` は 1 つ（`operationtype: 0`、`esc_step_from: 1`、`esc_step_to: 1`、`opmessage.mediatypeid` が Step 1 の ID、`opmessage_usr` が `zabbix-mobile`）、`recovery_operations` も同じ宛先とメディアタイプで 1 つ。

Expected: actionid が返り、`action_get` で `status: 0`。

- [ ] **Step 4: 利用者に端末を登録してもらう**

利用者に次を頼む。

1. Web 画面に管理者でログインし、*Users > Devices* で `zabbix-mobile` の端末を追加する。この操作ができない場合は、管理者ログインのロール（`Super admin without API`）で端末の管理権限を有効にする（利用者の確認後、`role_update`）。
2. iPhone に公式の Zabbix アプリを入れ、表示された QR コードを読む。

Expected: `zabbix-mobile` に Push メディアが付き、アプリに障害一覧が出る。付いたメディアの深刻度が全部（63）、常時有効でなければ `user_update` で直す。

- [ ] **Step 5: 障害と復旧の Push を確かめる**

Web 画面でメディアタイプの *Test* を `zabbix-mobile` 宛てに実行し、届いたら、実際のトリガーで障害と復旧を起こす（手でクローズできるトリガーがなければ、テスト用のトラッパーアイテムとトリガーを `zabbix-mobile` が読めるホストに作り、`zabbix_sender` で値を送って発生と復旧を起こし、確認後に消す）。

Expected: 利用者が iPhone で障害と復旧の両方の通知を受け取ったと答える。受け取れなければ Task 5 以降に進まない。

### Task 5: `zabbix.rewse.jp` の `/zabbix` を閉じる

**Files:**
- Modify: `roles/zabbix_server/templates/zabbix.rewse.jp.conf.j2`
- Modify: `roles/zabbix_server/templates/zabbix-api.conf.j2`（コメントだけ）
- Test: `tests/test_internet_exposure.py`（`ZabbixPublicVhostTest`）

**Interfaces:**
- Consumes: `zabbix-api.conf.j2` の `/zabbix` と `/zabbix/api_jsonrpc.php` の `Require ip`

- [ ] **Step 1: 失敗するテストに書き換える**

`ZabbixPublicVhostTest.test_vhost_opens_zabbix_to_everyone` を `test_vhost_limits_zabbix_like_the_default_host` に置き換え、クラスのコメントを今の構成に合わせる。

```python
def test_vhost_limits_zabbix_like_the_default_host(self):
    text = render_vhost(ZABBIX_SERVER, f"{self.HOSTNAME}.conf.j2", zabbix_server_hostname=self.HOSTNAME)
    default = render_vhost(ZABBIX_SERVER, "zabbix-api.conf.j2")
    self.assertIn(f"ServerName {self.HOSTNAME}", text)
    self.assertIn("RedirectMatch ^/$ /zabbix/", text)
    self.assertNotIn("Require all granted", text)
    self.assertEqual(require_ip_blocks(text), require_ip_blocks(default))
    # vhost の Location はサーバー全体のあとに合成されるので、API の制限が /zabbix のあとにある
    self.assertLess(text.index('<Location "/zabbix">'), text.index('<Location "/zabbix/api_jsonrpc.php">'))
    self.assertIn("AcceptPathInfo Off", text)
    self.assertIn("Require all denied", text)  # ログインページの <If>
```

- [ ] **Step 2: テストが失敗することを確かめる**

Run: `uv run --with pytest --with ansible-core pytest tests/test_internet_exposure.py -q -k ZabbixPublicVhost`
Expected: FAIL（`Require all granted` が残っている）

- [ ] **Step 3: vhost とコメントを書き換える**

vhost の `/zabbix` に `zabbix-api.conf.j2` と同じ `Require ip` を書き、そのあとに `/zabbix/api_jsonrpc.php` の `<Location>` を同じ接続元で書く。ヘッダーコメントは、IntelliTrend Mobile の記述を消し、この名前が CloudFront 経由でも既定 vhost と同じ接続元に限られることと、Location の合成順のために API の制限を vhost にも書くことを説明する。`zabbix-api.conf.j2` の IntelliTrend Mobile の段落も、`zabbix.rewse.jp` が同じ制限を繰り返す旨に書き直す。

- [ ] **Step 4: テスト全体を通す**

Run: `uv run --with pytest --with ansible-core pytest tests -q`
Expected: PASS（`test_cloudfront_origin.py` の vhost 一覧のテストも通る）

- [ ] **Step 5: コミットする**

```bash
git add roles/zabbix_server/templates/zabbix.rewse.jp.conf.j2 roles/zabbix_server/templates/zabbix-api.conf.j2 tests/test_internet_exposure.py
git commit -m "fix(zabbix_server): limit zabbix.rewse.jp to trusted networks"
```

- [ ] **Step 6: check と適用をする**

Run: `direnv exec /Volumes/ExternalHD/git/ansible-playbooks ansible-playbook home-primary.yml --tags zabbix_server_apache --check --diff` のあと、同じコマンドを `--check --diff` なしで実行する。
Expected: どちらも終了コード 0、`failed=0`。差分は vhost だけ。

- [ ] **Step 7: 外からは閉じ、内からは使えることを確かめる**

- CloudFront のエッジ IP を `curl -s 'https://dns.google/resolve?name=zabbix.rewse.jp&type=A'` で取り、alfa から `curl -4 -s -o /dev/null -w '%{http_code}\n' --resolve zabbix.rewse.jp:443:<edge-ip> https://zabbix.rewse.jp/zabbix/` と `/zabbix/api_jsonrpc.php`（POST）を送る。fox の `other_vhosts_access.log` で接続元が VPN でないことを確かめる。Expected: どちらも 403。
- 自宅の Mac から `https://zabbix.rewse.jp/zabbix/` を開く。Expected: 200（ログイン画面）。
- `mcporter call zabbix.apiinfo_version`。Expected: `"8.0.0"`。
- 利用者に、オフィスから Web 画面を開けるか、5G の iPhone から `https://zabbix.rewse.jp/zabbix/` が 403 になるかを、できるときに確かめてもらう。

### Task 6: 他のリポジトリの後始末

**Files:**
- Modify（`~/git/security-findings`）: `zabbix.rewse.jp` のペンテストに関わるファイル（`targets.toml`、`infra/template.yaml`、`tests/`、`README.md`、`docs/setup.md` のうち該当するもの）
- Modify（`~/git/cloudfront-waf`）: `infra/template.yaml` の `RateLimitZabbixApi` のコメント

- [ ] **Step 1: security-findings の AGENTS.md と現状を読む**

Run: `cd ~/git/security-findings && git -P pull --ff-only && rg -n -i 'zabbix' --glob '!**/archive/**' .`
Expected: 消す箇所の一覧が得られる。ブランチ、デプロイ、検証の手順は AGENTS.md に従う。

- [ ] **Step 2: ペンテストを外す変更を、そのリポジトリのテストを通してコミットする**

Run: AGENTS.md の検証コマンド
Expected: PASS。コミットメッセージは `feat: stop pentesting zabbix.rewse.jp`、本文に「Apache が信頼済みネットワーク以外を拒否するため」と書く。

- [ ] **Step 3: 利用者の確認を取ってデプロイし、TXT レコードを消す**

AGENTS.md の手順でデプロイし、`list-resource-record-sets` で `_aws_securityagent-challenge.zabbix.rewse.jp` の TXT を読んで、その値で DELETE する。
Expected: スタック更新が成功し、対象ドメインとペンテストの一覧から `zabbix.rewse.jp` が消え、TXT が解決しない。

- [ ] **Step 4: cloudfront-waf のコメントを直す**

`RateLimitZabbixApi` の上のコメントを、API を呼ぶのが自宅とオフィスのクライアントだけになった旨に書き直す。ルールの値は変えない。そのリポジトリの AGENTS.md の検証を通してコミットする（コメントだけなのでデプロイしない）。
Expected: テストが通る。

- [ ] **Step 5: 利用者の確認を取って両リポジトリを push する**

Expected: 各リポジトリの CI が success。

### Task 7: IntelliTrend Mobile を廃止する

**Files:** なし（Zabbix API と 1Password）

- [ ] **Step 1: 消す対象を一覧にして利用者の確認を取る**

`mediatype_get`、`user_get`、`role_get`、`usergroup_get` で IntelliTrend Mobile のメディアタイプ（id 4）、ユーザー `intellitrend-mobile`（id 4）、ロール（id 5）、グループ（id 15）を確かめ、管理者ログインに付いた IntelliTrend Mobile のメディアも一覧にする。
Expected: 利用者が削除を承認する。

- [ ] **Step 2: 消す**

順に、管理者ログインの IntelliTrend Mobile メディアを `user_update` で外す、`user_delete`（`intellitrend-mobile`）、`usergroup_delete`、`role_delete`、`mediatype_delete`。
Expected: どの `*_get` にも IntelliTrend Mobile が出ない。`Push - Mobile app` と `zabbix-mobile` は残っている。

- [ ] **Step 3: 1Password と利用者側の作業を頼む**

1Password `ansible` 保管庫の「Zabbix - IntelliTrend Mobile」（`kzje5rf2g66a5upywa2ivrxxdy`）のアーカイブ、IntelliTrend Mobile のサブスクリプションの解約、アプリの削除を利用者に頼む。
Expected: 利用者が済んだと答える。

### Task 8: 仕上げ

**Files:**
- Move: `docs/superpowers/specs/2026-12-06-zabbix-mobile-app-design.md` → `docs/superpowers/archive/specs/`
- Move: `docs/superpowers/plans/2026-12-06-zabbix-mobile-app.md` → `docs/superpowers/archive/plans/`

- [ ] **Step 1: 全体の検証を流す**

Run: `uvx --with pre-commit-uv==4.3.0 pre-commit@4.6.2 run --all-files --show-diff-on-failure` と `uv run --with pytest --with ansible-core pytest tests -q`
Expected: すべて Passed、pytest が PASS。

- [ ] **Step 2: home-primary の全体 check を流す**

Run: `direnv exec /Volumes/ExternalHD/git/ansible-playbooks ansible-playbook home-primary.yml --check`
Expected: 終了コード 0、`failed=0`。

- [ ] **Step 3: 利用者の確認を取ってブランチを push し、PR を作る**

PR のタイトルは `feat: move Zabbix notifications to the official mobile app`。本文は issue-pr-format スキルに従う。
Expected: CI が success。Pullfrog が自動でマージしなければ、利用者にマージを頼む。

- [ ] **Step 4: マージのコミットで spec と plan をアーカイブに移す**

squash マージの前に、ブランチで `git mv` で両ファイルを `docs/superpowers/archive/` に移してコミットする。
Expected: main に spec と plan が archive の下にある。
