# compose の env ファイルとコンテナ更新の整理 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** mailboxd の認証情報ファイルを `credentials.env` にし、mailboxd・drivelens・teslamate のコンテナ作り直しを 1 回にする。

**Architecture:** env ファイルの変更は `state: present` の `Update <service>` handler、bind mount ファイルの変更は `state: restarted` の `Restart <service>` handler に通知する。compose ファイルのタスクは通知しない。

**Tech Stack:** Ansible、community.docker.docker_compose_v2、Python unittest（pytest で実行）

**Spec:** `docs/superpowers/specs/2026-12-28-compose-env-file-convergence-design.md`

## Global Constraints

- `recreate: always` を 3 ロールの handler から無くす。
- `Update <service>` は `state: present`、`recreate` なし。`Restart <service>` は `state: restarted`。handler ファイル内で `Update` を `Restart` より前に置く。
- 既存の `when`（check mode、drivelens の `__drivelens_compose_file.stat.exists`）、teslamate の `services`、mailboxd の `wait: true`・`wait_timeout: 120` を両方の handler に引き継ぐ。teslamate の `Update` は `pull: never` も引き継ぐ。
- テストのコマンドは `uv run -q --with pytest --with ansible-core pytest tests -q`。

## Review Focus

- config タグだけの実行: env の変更で `Update` が通知されること（各タスクの notify テスト）。
- 移行中の古い `.env`: mailboxd の `Start container` より前に消えること（Task 1 の順序テスト）。
- env と bind mount の同時変更: `Update` の後に `Restart` が走ること（handler の順序テスト）。
- drivelens の config タグを compose がない新しいホストで流す: 両 handler が `stat.exists` で止まること（Task 2）。
- teslamate のサービス別 handler: 片方の env 変更で他方を作り直さないこと（`services` のテスト、Task 3）。

---

### Task 1: mailboxd

**Files:**
- Modify: `tests/test_mailboxd.py`
- Modify: `roles/mailboxd/tasks/config.yml`、`roles/mailboxd/tasks/container.yml`、`roles/mailboxd/templates/compose.yaml.j2`、`roles/mailboxd/handlers/main.yml`

**Interfaces:**
- Produces: handler 名 `Update mailboxd`、`Restart mailboxd`。テストヘルパー `handlers() -> list` と `handler_named(name: str) -> dict`（`tests/test_mailboxd.py` 内、`roles/mailboxd/handlers/main.yml` を読む）。

- [ ] **Step 1: Write the failing test**

`tests/test_mailboxd.py` に `handlers()` と `handler_named()` を足し、`test_env_file_is_root_only_and_recreates_the_container`、`test_config_change_recreates_the_container`、`test_recreate_handler_rereads_the_env_file`、`test_recreate_handler_waits_for_healthy`、`test_compose_change_recreates_the_container` を次に置き換える。`test_container_reads_secrets_from_the_env_file_only` は期待値の `path` を `"credentials.env"` に変える。

```python
def test_env_file_is_root_only_and_updates_the_container(self):
    task = task_named("config.yml", "config | Deploy environment file")
    template = task["ansible.builtin.template"]
    self.assertEqual(template["dest"], "/etc/compose/mailboxd/credentials.env")
    self.assertEqual(template["mode"], "0600")
    self.assertEqual(task["notify"], "Update mailboxd")
    self.assertTrue(task["no_log"])

def test_config_change_restarts_the_container(self):
    task = task_named("config.yml", "config | Deploy configuration file")
    self.assertEqual(task["notify"], "Restart mailboxd")

def test_update_handler_converges_without_forcing(self):
    compose = handler_named("Update mailboxd")["community.docker.docker_compose_v2"]
    self.assertEqual(compose["state"], "present")
    self.assertNotIn("recreate", compose)
    self.assertIs(compose["wait"], True)
    self.assertEqual(compose["wait_timeout"], 120)

def test_restart_handler_restarts_and_waits(self):
    compose = handler_named("Restart mailboxd")["community.docker.docker_compose_v2"]
    self.assertEqual(compose["state"], "restarted")
    self.assertIs(compose["wait"], True)
    self.assertEqual(compose["wait_timeout"], 120)

def test_update_runs_before_restart(self):
    names = [h["name"] for h in handlers()]
    self.assertLess(names.index("Update mailboxd"), names.index("Restart mailboxd"))
    self.assertNotIn("Recreate mailboxd", names)

def test_compose_change_is_applied_by_the_start_task(self):
    task = task_named("container.yml", "container | Deploy compose file")
    self.assertNotIn("notify", task)

def test_legacy_env_file_is_removed_before_the_start(self):
    names = [t["name"] for t in yaml.safe_load((ROLE / "tasks" / "container.yml").read_text())]
    task = task_named("container.yml", "container | Remove legacy environment file")
    self.assertEqual(
        task["ansible.builtin.file"],
        {"path": "/etc/compose/mailboxd/.env", "state": "absent"},
    )
    self.assertLess(names.index("container | Deploy compose file"),
                    names.index("container | Remove legacy environment file"))
    self.assertLess(names.index("container | Remove legacy environment file"),
                    names.index("container | Start container"))
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run -q --with pytest --with ansible-core pytest tests/test_mailboxd.py -q`
Expected: 上のテストが FAIL（dest、notify、handler 名の不一致、StopIteration）

- [ ] **Step 3: Implement mailboxd**

- config.yml: env の dest を `credentials.env`、notify を `Update mailboxd`。config.yaml の notify を `Restart mailboxd`。
- compose.yaml.j2: `path: credentials.env`、`.env` でない理由のコメント。
- container.yml: compose タスクの notify を消す。compose タスクの直後に `container | Remove legacy environment file`（Start より前に置く理由と、全ホスト収束後に削除することをコメントに書く）。
- handlers/main.yml: `Recreate mailboxd` を `Update mailboxd`（state present、wait）と `Restart mailboxd`（state restarted、wait）に置き換える。

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run -q --with pytest --with ansible-core pytest tests -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add tests/test_mailboxd.py roles/mailboxd
git commit -m "fix(mailboxd): rename the env file and converge the container once"
```

### Task 2: drivelens

**Files:**
- Modify: `tests/test_drivelens.py`、`roles/drivelens/tasks/config.yml`、`roles/drivelens/handlers/main.yml`

**Interfaces:**
- Produces: handler 名 `Update drivelens`、`Restart drivelens`。

- [ ] **Step 1: Write the failing test**

`test_restart_handler_waits_for_the_project` を `test_handlers_wait_for_the_project` にし、`Update drivelens` と `Restart drivelens` の両方で `"__drivelens_compose_file.stat.exists"` が `str(handler["when"])` に含まれることを確かめる（stat タスクの検証はそのまま）。次を足す。

```python
def test_env_file_updates_and_ca_bundle_restarts(self):
    config = {t["name"]: t for t in tasks("config.yml")}
    self.assertEqual(config["config | Deploy environment file"]["notify"], "Update drivelens")
    self.assertEqual(config["config | Download Amazon RDS CA bundle"]["notify"], "Restart drivelens")

def test_handlers_converge_once(self):
    handlers = {h["name"]: h for h in yaml.safe_load((ROLE / "handlers" / "main.yml").read_text())}
    update = handlers["Update drivelens"]["community.docker.docker_compose_v2"]
    restart = handlers["Restart drivelens"]["community.docker.docker_compose_v2"]
    self.assertEqual(update["state"], "present")
    self.assertNotIn("recreate", update)
    self.assertEqual(restart["state"], "restarted")
    self.assertNotIn("recreate", restart)
    names = list(handlers)
    self.assertLess(names.index("Update drivelens"), names.index("Restart drivelens"))
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run -q --with pytest --with ansible-core pytest tests/test_drivelens.py -q`
Expected: KeyError `Update drivelens`、notify の不一致

- [ ] **Step 3: Implement drivelens**

config.yml の env の notify を `Update drivelens`。handlers に `Update drivelens`（state present、既存の when）を `Restart drivelens` の前に足し、`Restart drivelens` を `state: restarted` にして `recreate` を消す。`config | Check compose file` のコメントを両 handler に合わせる。

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run -q --with pytest --with ansible-core pytest tests -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add tests/test_drivelens.py roles/drivelens
git commit -m "fix(drivelens): converge the container once on env file changes"
```

### Task 3: teslamate

**Files:**
- Modify: `tests/test_teslamate_grafana_datasource.py`、`roles/teslamate/tasks/config.yml`、`roles/teslamate/handlers/main.yml`

**Interfaces:**
- Produces: handler 名 `Update teslamate`、`Update teslamate-grafana`、`Restart teslamate`、`Restart teslamate-grafana`。

- [ ] **Step 1: Write the failing test**

`ConfigTasksTest` に足す（CA と datasource の既存テストはそのまま）。

```python
def test_env_files_update_their_own_service(self):
    self.assertEqual(self.tasks["config | Deploy environment file"]["notify"], "Update teslamate")
    self.assertEqual(self.tasks["config | Deploy Grafana environment file"]["notify"], "Update teslamate-grafana")

def test_handlers_converge_once(self):
    handlers = {h["name"]: h for h in yaml.safe_load((ROLE / "handlers" / "main.yml").read_text())}
    names = list(handlers)
    for service in ("teslamate", "teslamate-grafana"):
        update = handlers[f"Update {service}"]["community.docker.docker_compose_v2"]
        restart = handlers[f"Restart {service}"]["community.docker.docker_compose_v2"]
        self.assertEqual((update["state"], update["services"], update["pull"]), ("present", [service], "never"))
        self.assertNotIn("recreate", update)
        self.assertEqual((restart["state"], restart["services"]), ("restarted", [service]))
        self.assertNotIn("recreate", restart)
        self.assertLess(names.index(f"Update {service}"), names.index(f"Restart {service}"))
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run -q --with pytest --with ansible-core pytest tests/test_teslamate_grafana_datasource.py -q`
Expected: 新しい 2 テストが FAIL

- [ ] **Step 3: Implement teslamate**

config.yml の 2 つの env タスクの notify を `Update teslamate` / `Update teslamate-grafana`。handlers に 2 つの `Update` を `Restart` の前に足し、`Restart` を `state: restarted` にして `recreate` と `pull` を消す（restarted は pull しない）。

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run -q --with pytest --with ansible-core pytest tests -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add tests/test_teslamate_grafana_datasource.py roles/teslamate
git commit -m "fix(teslamate): converge the containers once on env file changes"
```

### Task 4: 検証と PR

- [ ] **Step 1: lint**

Run: `git add -A && uvx --with pre-commit-uv==4.3.0 pre-commit@4.6.2 run --all-files --show-diff-on-failure`
Expected: exit 0（Galaxy が 503 のときの ansible-lint 失敗は外部要因として記録）

- [ ] **Step 2: fox で check**

Run: `OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES direnv exec /Volumes/ExternalHD/git/ansible-playbooks ansible-playbook home-primary.yml --check --diff --tags mailboxd,drivelens,teslamate`
Expected: exit 0。mailboxd の compose diff が `.env` → `credentials.env` だけで、`Remove legacy environment file` が changed。

- [ ] **Step 3: spec と plan をアーカイブする**

```bash
git mv docs/superpowers/specs/2026-12-28-compose-env-file-convergence-design.md docs/superpowers/archive/specs/
git mv docs/superpowers/plans/2026-12-28-compose-env-file-convergence.md docs/superpowers/archive/plans/
git commit -m "docs: archive compose env file convergence spec and plan"
```

- [ ] **Step 4: PR を作る**

push と PR はユーザーの確認を取ってから別々のコマンドで行う。PR タイトルは `fix: converge compose containers once on env file changes`。

- [ ] **Step 5: マージ後に apply する**

origin/main の worktree から `--tags mailboxd,drivelens,teslamate` で apply し、`/etc/compose/mailboxd/.env` が無いこと、4 コンテナが Up であることを確かめる。
