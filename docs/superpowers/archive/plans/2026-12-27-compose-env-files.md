# compose ファイルの diff 表示 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** couchdb・litellm・nvr の認証情報を `/etc/compose/<role>/.env` に移し、compose ファイルの diff を表示する。

**Architecture:** mailboxd と同じ形にする。`templates/env.j2` を `no_log` で 0600 の `.env` に書き、compose は `env_file`（format: raw）で読む。`.env` の変更は `Recreate <role>` handler（`recreate: always`）で反映する。

**Tech Stack:** Ansible、community.docker.docker_compose_v2、Jinja2、Python unittest（pytest で実行）

**Spec:** `docs/superpowers/specs/2026-12-27-compose-env-files-design.md`

## Global Constraints

- `.env` の dest は `/etc/compose/<role>/.env`、owner/group は root、mode は `"0600"`、`no_log: true`、notify は `Recreate <role>`。
- compose の `env_file` は `[{path: .env, format: raw}]`。
- `container | Deploy compose file` に `diff: false` を置かない。mode は `"0644"`。
- 既存の `Restart <role>` handler は消さない。
- テンプレートは `{{ ansible_managed | comment }}` で始める。

## Review Focus

- `$` を含むパスワード: `format: raw` で Compose が展開しないこと。テストで `env_file` の値を固定する（各タスクの Step 1）。
- `<role>_container` タグ単独実行: `.env` タスクが container.yml にあり、compose ディレクトリ作成より後にあること。テストで順序を確かめる。
- 認証情報の漏れ: compose の描画結果に秘密の値が含まれないこと。テストで番兵値を使って確かめる。
- check mode: `Recreate` handler が check mode で動かないこと（`when: not ansible_check_mode`）。テストで確かめる。
- 既存コンテナへの反映: 初回 apply で `.env` が新規作成され、`Recreate` が走ってコンテナが新しい env で作り直されること。Task 4 の apply 後に `docker inspect` で確かめる。

---

### Task 1: 共通テストと couchdb

**Files:**
- Create: `tests/test_compose_env_files.py`
- Create: `roles/couchdb/templates/env.j2`
- Modify: `roles/couchdb/templates/compose.yaml.j2`
- Modify: `roles/couchdb/tasks/container.yml`
- Modify: `roles/couchdb/handlers/main.yml`

**Interfaces:**
- Produces: `tests/test_compose_env_files.py` の `ROLES: dict[str, dict]`。キーはロール名、値は `{"service": str, "secrets": dict[str, str], "env": dict[str, str], "environment": list[str] | None}`。`secrets` は描画に渡す変数名と番兵値、`env` は `.env` に出るべき `KEY: 値`、`environment` は compose の `environment` に残るべき行（なければ `None`）。Task 2・3 はこの dict にエントリを足すだけ。

- [ ] **Step 1: Write the failing test**

`tests/test_compose_env_files.py` を作る。描画は `jinja2.Environment(loader=FileSystemLoader(role/templates), undefined=jinja2.ChainableUndefined)`、`comment` フィルタは `tests/test_mailboxd.py` と同じ lambda。描画コンテキストは `ansible_managed`、`__<role>_image: {"ref": "img:1@sha256:0"}`、`secrets`。各テストは `for role, spec in ROLES.items(): with self.subTest(role=role):` で回す。

```python
ROLES = {
    "couchdb": {
        "service": "couchdb",
        "secrets": {"admin_user": "sentinel-user", "couchdb_password": "sentinel-pass$1"},
        "env": {"COUCHDB_USER": "sentinel-user", "COUCHDB_PASSWORD": "sentinel-pass$1"},
        "environment": None,
    },
}

def test_compose_carries_no_secret(self):
    text = render(role, "compose.yaml.j2", spec)
    for value in spec["secrets"].values():
        self.assertNotIn(value, text)

def test_compose_reads_the_env_file_raw(self):
    service = yaml.safe_load(render(role, "compose.yaml.j2", spec))["services"][spec["service"]]
    self.assertEqual(service["env_file"], [{"path": ".env", "format": "raw"}])
    self.assertEqual(service.get("environment"), spec["environment"])

def test_env_file_lists_the_secrets(self):
    lines = [l for l in render(role, "env.j2", spec).splitlines() if l and not l.startswith("#")]
    self.assertEqual(dict(l.split("=", 1) for l in lines), spec["env"])

def test_env_file_task_is_root_only_and_recreates(self):
    task = task_named(role, "container | Deploy environment file")
    template = task["ansible.builtin.template"]
    self.assertEqual(template["dest"], f"/etc/compose/{role}/.env")
    self.assertEqual((template["owner"], template["group"], template["mode"]), ("root", "root", "0600"))
    self.assertIs(task["no_log"], True)
    self.assertEqual(task["notify"], f"Recreate {role}")

def test_env_file_follows_the_compose_directory(self):
    names = [t["name"] for t in container_tasks(role)]
    self.assertLess(names.index("container | Create compose directory"),
                    names.index("container | Deploy environment file"))

def test_compose_task_shows_its_diff(self):
    task = task_named(role, "container | Deploy compose file")
    self.assertNotIn("diff", task)
    self.assertEqual(task["ansible.builtin.template"]["mode"], "0644")

def test_recreate_handler_rereads_the_env_file(self):
    handler = handler_named(role, f"Recreate {role}")
    compose = handler["community.docker.docker_compose_v2"]
    self.assertEqual(compose["project_src"], f"/etc/compose/{role}")
    self.assertEqual((compose["state"], compose["recreate"]), ("present", "always"))
    self.assertEqual(handler["when"], "not ansible_check_mode")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --with pytest --with ansible-core pytest tests/test_compose_env_files.py -v`
Expected: FAIL。`env.j2` の TemplateNotFound、`env_file` の KeyError、`Deploy environment file` が見つからない StopIteration など。

- [ ] **Step 3: Implement couchdb**

- `roles/couchdb/templates/env.j2`: 先頭に `{{ ansible_managed | comment }}`、続けて `COUCHDB_USER={{ admin_user }}` と `COUCHDB_PASSWORD={{ couchdb_password }}`。
- `compose.yaml.j2`: `environment` ブロックを消し、mailboxd と同じコメント付きで `env_file: [{path: .env, format: raw}]` を足す。
- `tasks/container.yml`: `container | Create compose directory` の直後に `container | Deploy environment file` を置く（Global Constraints の値、コメントは「Carries the admin credentials. Docker reads it as root and hands the values to the container.」）。`Deploy compose file` から `diff: false` とコメントを消し、mode を `"0644"` にする。
- `handlers/main.yml`: `Restart couchdb` の後に `Recreate couchdb` を足す（mailboxd の `Recreate mailboxd` から `wait`/`wait_timeout` を除いた形、restart では env が変わらない旨のコメントと check mode のコメント付き）。

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run --with pytest --with ansible-core pytest tests/test_compose_env_files.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add tests/test_compose_env_files.py roles/couchdb
git commit -m "feat(couchdb): read credentials from a compose env file"
```

### Task 2: litellm

**Files:**
- Modify: `tests/test_compose_env_files.py`
- Create: `roles/litellm/templates/env.j2`
- Modify: `roles/litellm/templates/compose.yaml.j2`、`roles/litellm/tasks/container.yml`、`roles/litellm/handlers/main.yml`

**Interfaces:**
- Consumes: Task 1 の `ROLES`

- [ ] **Step 1: Write the failing test**

`ROLES` に追加する。

```python
"litellm": {
    "service": "litellm",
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --with pytest --with ansible-core pytest tests/test_compose_env_files.py -v`
Expected: litellm の subTest が FAIL（couchdb は PASS のまま）。

- [ ] **Step 3: Implement litellm**

Task 1 Step 3 と同じ形。`environment` には `AWS_REGION_NAME=us-east-1` だけを残す。`.env` のコメントは「Carries the AWS keys and the LiteLLM master and salt keys.」。

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run --with pytest --with ansible-core pytest tests/test_compose_env_files.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add tests/test_compose_env_files.py roles/litellm
git commit -m "feat(litellm): read credentials from a compose env file"
```

### Task 3: nvr

**Files:**
- Modify: `tests/test_compose_env_files.py`
- Create: `roles/nvr/templates/env.j2`
- Modify: `roles/nvr/templates/compose.yaml.j2`、`roles/nvr/tasks/container.yml`、`roles/nvr/handlers/main.yml`

**Interfaces:**
- Consumes: Task 1 の `ROLES`

- [ ] **Step 1: Write the failing test**

`ROLES` に追加する。サービス名は `frigate`。

```python
"nvr": {
    "service": "frigate",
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --with pytest --with ansible-core pytest tests/test_compose_env_files.py -v`
Expected: nvr の subTest が FAIL

- [ ] **Step 3: Implement nvr**

Task 1 Step 3 と同じ形。`.env` は RTSP、MQTT の順に元の compose と同じ並びで書く。コメントは「Carries the camera RTSP and MQTT credentials.」。

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run --with pytest --with ansible-core pytest tests -q`
Expected: 全テスト PASS

- [ ] **Step 5: Commit**

```bash
git add tests/test_compose_env_files.py roles/nvr
git commit -m "feat(nvr): read credentials from a compose env file"
```

### Task 4: 検証

**Files:** なし（lint で整形が入った場合のみ）

- [ ] **Step 1: lint**

Run: `git add -A && uvx --with pre-commit-uv==4.3.0 pre-commit@4.6.2 run --all-files --show-diff-on-failure`
Expected: すべて Passed。整形が入ったらコミットする。

- [ ] **Step 2: fox で check**

Run（worktree 内）: `OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES direnv exec /Volumes/ExternalHD/git/ansible-playbooks ansible-playbook home-primary.yml --check --diff --tags couchdb_container,litellm_container,nvr_container`
Expected: exit 0。3 ロールの `Deploy compose file` に diff が出て、`environment` の認証情報行が消え `env_file` が増える。認証情報の値はログに出ない（`rg` で各 `.env` タスクの出力が `censored` であることを確認）。

- [ ] **Step 3: spec と plan をアーカイブする**

PR は squash マージなので、アーカイブの移動を PR に含める。

```bash
git mv docs/superpowers/specs/2026-12-27-compose-env-files-design.md docs/superpowers/archive/specs/
git mv docs/superpowers/plans/2026-12-27-compose-env-files.md docs/superpowers/archive/plans/
git commit -m "docs: archive compose env files spec and plan"
```

- [ ] **Step 4: PR を作る**

push と PR はユーザーの確認を取ってから、別々のコマンドで行う。PR タイトルは `feat: show diffs of every compose file`。

- [ ] **Step 5: マージ後に apply して確かめる**

origin/main の worktree から Step 2 と同じタグで apply する（`--check --diff` なし）。`docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' couchdb litellm frigate | cut -d= -f1` で環境変数名がそろっていること、3 コンテナが Up であることを確かめる。
