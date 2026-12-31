# Ubuntu 26.04 LTS アップグレード準備 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 24.04 と 26.04 の両方で同じ playbook が check と apply を終了コード 0 で終え、26.04 へ上げた直後の apply で APT source、PHP の設定、kernel command line が 26.04 向けに戻るようにする。

**Architecture:** 既存ロールのコンポーネントを個別に直す。リリースで値が変わるものは `ansible_facts['distribution_release']` から引き、A/B ブートの有無はブートパーティションの中身で判断する。

**Tech Stack:** Ansible（ansible-core）、pytest（`uv run --with pytest --with ansible-core pytest tests`）、pre-commit。

**Spec:** `docs/superpowers/specs/2026-12-31-ubuntu-2604-readiness-design.md`

## Global Constraints

- リポジトリの `AGENTS.md` の Ansible Conventions に従う（タスク名の component 接頭辞、`register` は `__<role>_`、`mode` は `"0644"` 形式、`command` には理由のコメントと `changed_when`）。
- コードのコメントは英語で、現在のコードについて書く。
- check mode は変更を加えず、失敗しない。
- 2 回目の apply は `changed=0`。
- テストは `uv run --with pytest --with ansible-core pytest tests` で動く。テスト内で Jinja を評価するときは `jinja2` だけを使う（Ansible 固有のフィルタやテストを使わない式にする）。

## Review Focus

- A/B 移行前の 24.04 ホスト（ルートに `cmdline.txt` だけがある）で、nvme と serial が今と同じファイルを編集する。Task 4 のテストで固定する。
- 移行後に `new/` がない（stable 状態）ホストで、`current/cmdline.txt` だけを編集し、ルートのファイルを作らない。Task 4 のテストで固定する。
- `old/cmdline.txt` は編集しない。Task 4 のテストで固定する。
- `chrony` が未導入のホストでの check mode が失敗しない。Task 5 で `when` を付け、Task 6 の check で確かめる。
- `mysql-apt-config/repo-codename` がすでにリリースと一致するホストで、`dpkg-reconfigure` が走らず `changed=0` になる。Task 3 のテストと Task 6 の 2 回目の apply で確かめる。

---

### Task 1: httpd の PHP バージョンと PCRE JIT

**Files:**
- Modify: `roles/httpd/vars/ubuntu.yml`
- Create: `roles/httpd/files/pcre-jit.ini`
- Modify: `roles/httpd/tasks/php.yml`
- Test: `tests/test_httpd_php.py`

**Interfaces:**
- Produces: `httpd_php_versions`（コードネームから PHP 版への dict）、`httpd_php_version`（既存の名前のまま）

- [ ] **Step 1: Write the failing test**

`tests/test_httpd_php.py` に次のテストを書く。YAML は `yaml.safe_load` で読む。

```python
def test_php_version_follows_the_release(self):
    data = yaml.safe_load(VARS.read_text())
    self.assertEqual(data["httpd_php_versions"], {"noble": "8.3", "resolute": "8.5"})
    env = jinja2.Environment(undefined=jinja2.StrictUndefined)
    expr = data["httpd_php_version"]
    for release, version in (("noble", "8.3"), ("resolute", "8.5")):
        facts = {"distribution_release": release}
        rendered = env.from_string(expr).render(
            httpd_php_versions=data["httpd_php_versions"], ansible_facts=facts
        )
        self.assertEqual(rendered, version)
    with self.assertRaises(jinja2.UndefinedError):
        env.from_string(expr).render(
            httpd_php_versions=data["httpd_php_versions"],
            ansible_facts={"distribution_release": "questing"},
        )

def test_pcre_jit_is_disabled(self):
    lines = [l for l in INI.read_text().splitlines() if l and not l.startswith(";")]
    self.assertEqual(lines, ["pcre.jit=0"])

def test_pcre_jit_module_is_enabled(self):
    tasks = {t["name"]: t for t in yaml.safe_load(PHP.read_text())}
    copy = tasks["php | Copy PCRE JIT config"]["ansible.builtin.copy"]
    self.assertEqual(copy["src"], "pcre-jit.ini")
    self.assertEqual(copy["dest"], "/etc/php/{{ httpd_php_version }}/mods-available")
    self.assertEqual(tasks["php | Copy PCRE JIT config"]["notify"], "Restart Apache")
    self.assertEqual(
        tasks["php | Enable PCRE JIT module"]["ansible.builtin.command"],
        "phpenmod -v {{ httpd_php_version }} -s ALL pcre-jit",
    )
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --with pytest --with ansible-core pytest tests/test_httpd_php.py -v`
Expected: FAIL（`KeyError: 'httpd_php_versions'`、`FileNotFoundError`、`KeyError: 'php | Copy PCRE JIT config'`）

- [ ] **Step 3: Implement**

`vars/ubuntu.yml` に `httpd_php_versions: {noble: "8.3", resolute: "8.5"}` を置き、`httpd_php_version: "{{ httpd_php_versions[ansible_facts['distribution_release']] }}"` にする。コメントは「Ubuntu が各リリースで出す PHP の版。未知のリリースでは undefined で止まる」趣旨。

`files/pcre-jit.ini` は timezone.ini と同じ見出し（`; configuration for php common module`、`; priority=20`）に、26.04 の Apache unit の `MemoryDenyWriteExecute=yes` で mod-php の PCRE JIT 確保が失敗するので JIT なしで照合する、という英語コメントと `pcre.jit=0` を置く。

`tasks/php.yml` の先頭に `php | Copy PCRE JIT config`（timezone と同じ形、`notify: Restart Apache`）と `php | Enable PCRE JIT module`（既存の phpenmod タスクと同じコメント、`changed_when: false`、`notify: Restart Apache`）を足す。

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run --with pytest --with ansible-core pytest tests/test_httpd_php.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add roles/httpd tests/test_httpd_php.py
git commit -m "fix(httpd): follow the release's PHP and disable PCRE JIT"
```

### Task 2: zabbix-release の conffile を新しくする

**Files:**
- Modify: `roles/zabbix_agent/tasks/package.yml`
- Modify: `roles/zabbix_server/tasks/package.yml`
- Modify: `roles/zabbix_bridge_adapter/tasks/package.yml`
- Test: `tests/test_zabbix_release.py`

- [ ] **Step 1: Write the failing test**

```python
ROLES = ("zabbix_agent", "zabbix_bridge_adapter", "zabbix_server")

def test_release_package_takes_new_sources(self):
    for role in ROLES:
        with self.subTest(role=role):
            tasks = yaml.safe_load((REPO / "roles" / role / "tasks" / "package.yml").read_text())
            task = next(t for t in tasks if t["name"] == "package | Install zabbix-release package")
            self.assertEqual(task["ansible.builtin.apt"]["dpkg_options"], "force-confnew,force-confdef")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --with pytest --with ansible-core pytest tests/test_zabbix_release.py -v`
Expected: FAIL with `KeyError: 'dpkg_options'`

- [ ] **Step 3: Implement**

3 ロールの `package | Install zabbix-release package` の `ansible.builtin.apt` に `dpkg_options: force-confnew,force-confdef` を足す。コメントは「source ファイルはこのパッケージの conffile で、リリースアップグレードが無効化した内容を既定の confold では残してしまう」趣旨。

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run --with pytest --with ansible-core pytest tests/test_zabbix_release.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add roles/zabbix_agent roles/zabbix_server roles/zabbix_bridge_adapter tests/test_zabbix_release.py
git commit -m "fix(zabbix): restore the Zabbix sources after a release upgrade"
```

### Task 3: MySQL の APT source をリリースに追従させる

**Files:**
- Modify: `roles/database_client/tasks/mysql.yml`
- Test: `tests/test_database_client_mysql.py`

**Interfaces:**
- Produces: `__database_client_mysql_codename`（debconf タスクの register）

- [ ] **Step 1: Write the failing test**

```python
def test_codename_follows_the_release(self):
    tasks = {t["name"]: t for t in yaml.safe_load(MYSQL.read_text())}
    names = list(tasks)
    debconf = tasks["mysql | Set the repository codename"]
    self.assertEqual(debconf["ansible.builtin.debconf"], {
        "name": "mysql-apt-config",
        "question": "mysql-apt-config/repo-codename",
        "value": "{{ ansible_facts['distribution_release'] }}",
        "vtype": "select",
    })
    self.assertEqual(debconf["register"], "__database_client_mysql_codename")
    rewrite = tasks["mysql | Rewrite the repository list"]
    self.assertEqual(rewrite["ansible.builtin.command"], "dpkg-reconfigure -f noninteractive mysql-apt-config")
    self.assertEqual(rewrite["when"], "__database_client_mysql_codename is changed")
    self.assertIs(rewrite["changed_when"], True)
    self.assertEqual(
        tasks["mysql | Install client packages"]["ansible.builtin.apt"]["update_cache"],
        "{{ __database_client_mysql_codename is changed }}",
    )
    self.assertLess(names.index("mysql | Add apt repository"), names.index("mysql | Set the repository codename"))
    self.assertLess(names.index("mysql | Rewrite the repository list"), names.index("mysql | Install client packages"))
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --with pytest --with ansible-core pytest tests/test_database_client_mysql.py -v`
Expected: FAIL with `KeyError: 'mysql | Set the repository codename'`

- [ ] **Step 3: Implement**

テストどおりの 2 タスクを `mysql | Add apt repository` の直後に置き、`mysql | Install client packages` に `update_cache` を足す。debconf タスクのコメントは「mysql-apt-config は最初に設定したコードネームを保持し、再構成でも使い続ける」趣旨。command タスクのコメントは「パッケージの設定を再実行するモジュールがない。dpkg-reconfigure が debconf の回答から mysql.list を書き直す」趣旨。

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run --with pytest --with ansible-core pytest tests/test_database_client_mysql.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add roles/database_client tests/test_database_client_mysql.py
git commit -m "fix(database_client): follow the release in the MySQL repository"
```

### Task 4: A/B ブートの kernel command line

**Files:**
- Modify: `roles/raspberrypi/tasks/nvme.yml`
- Modify: `roles/mhz19/tasks/serial.yml`
- Test: `tests/test_boot_cmdline.py`

**Interfaces:**
- Produces: `__raspberrypi_cmdlines`、`__mhz19_cmdlines`（それぞれの find タスクの register）

- [ ] **Step 1: Write the failing test**

各ロールについて、find タスクと lineinfile タスクを読み、`loop` の式を `jinja2` で評価する。find の結果は `{"files": [{"path": ...}, ...]}` の形で与える。

```python
CASES = (
    ("raspberrypi", "nvme.yml", "nvme", "__raspberrypi_cmdlines",
     "nvme | Disable power saving on the kernel command line"),
    ("mhz19", "serial.yml", "serial", "__mhz19_cmdlines",
     "serial | Remove the serial console from the kernel command line"),
)
ROOT = "/boot/firmware/cmdline.txt"
CURRENT = "/boot/firmware/current/cmdline.txt"
NEW = "/boot/firmware/new/cmdline.txt"
OLD = "/boot/firmware/old/cmdline.txt"

def test_find_covers_the_boot_partition(self):
    # find: paths /boot/firmware, patterns cmdline.txt, recurse true, depth 2
    # register is the role's variable; the find task comes before lineinfile.

def test_classic_layout_edits_the_root_file(self):
    self.assertEqual(self.targets([ROOT]), [ROOT])

def test_stable_layout_edits_current_only(self):
    self.assertEqual(self.targets([CURRENT, OLD]), [CURRENT])

def test_untested_layout_edits_current_and_new(self):
    self.assertEqual(sorted(self.targets([CURRENT, NEW])), [CURRENT, NEW])

def test_lineinfile_uses_the_loop_item(self):
    # lineinfile path == "{{ item }}"
```

`targets(found)` は各 CASE の loop 式を `found` から作った find 結果で評価し、`ast.literal_eval` でリストに戻す（各ケースで両ロールが同じ結果になることを subTest で確かめる）。

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --with pytest --with ansible-core pytest tests/test_boot_cmdline.py -v`
Expected: FAIL（find タスクがない、`path` が固定値）

- [ ] **Step 3: Implement**

両ファイルの lineinfile の前に `<component> | Find the kernel command lines` を置く（`ansible.builtin.find`、`paths: /boot/firmware`、`patterns: cmdline.txt`、`recurse: true`、`depth: 2`、register は Interfaces の名前）。nvme では既存と同じ `when` を付ける。

lineinfile は `path: "{{ item }}"` にし、loop を次の式にする（Ansible 固有のフィルタを使わない）。

```yaml
loop: >-
  {{ (__raspberrypi_cmdlines.files | map(attribute='path')
  | select('in', ['/boot/firmware/current/cmdline.txt', '/boot/firmware/new/cmdline.txt'])
  | list) or ['/boot/firmware/cmdline.txt'] }}
```

コメントは「piboot-try は current/ で起動して new/ を試す。flash-kernel は新しいアセットを書くときだけ current/cmdline.txt を new/ へコピーするので、未試行の new/ にも同じ編集が要る。移行前のレイアウトではルートのファイルだけがある」趣旨。既存の backrefs と vfat のコメントは残す。

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run --with pytest --with ansible-core pytest tests/test_boot_cmdline.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add roles/raspberrypi/tasks/nvme.yml roles/mhz19/tasks/serial.yml tests/test_boot_cmdline.py
git commit -m "fix: edit the A/B boot kernel command lines on Raspberry Pi"
```

### Task 5: Raspberry Pi の時刻同期を Chrony にする

**Files:**
- Modify: `roles/raspberrypi/tasks/ntp.yml`
- Create: `roles/raspberrypi/templates/ntp.sources.j2`
- Modify: `roles/raspberrypi/vars/main.yml`
- Modify: `roles/raspberrypi/handlers/main.yml`
- Test: `tests/test_raspberrypi_ntp.py`

**Interfaces:**
- Produces: `raspberrypi_ntp_servers`（list）、`__raspberrypi_chrony`（apt の register）、handler `Restart chrony`

- [ ] **Step 1: Write the failing test**

```python
def test_servers(self):
    data = yaml.safe_load(VARS.read_text())
    self.assertEqual(data["raspberrypi_ntp_servers"], ["ntp.jst.mfeed.ad.jp", "ntp.nict.jp"])

def test_sources_file(self):
    env = jinja2.Environment(keep_trailing_newline=True)
    env.filters["comment"] = lambda s: "# " + s
    out = env.from_string(TEMPLATE.read_text()).render(
        ansible_managed="Ansible managed",
        raspberrypi_ntp_servers=["ntp.jst.mfeed.ad.jp", "ntp.nict.jp"],
    )
    lines = [l for l in out.splitlines() if l and not l.startswith("#")]
    self.assertEqual(lines, ["server ntp.jst.mfeed.ad.jp iburst", "server ntp.nict.jp iburst"])

def test_tasks(self):
    tasks = {t["name"]: t for t in yaml.safe_load(NTP.read_text())}
    self.assertEqual(list(tasks), [
        "ntp | Install Chrony", "ntp | Configure NTP servers", "ntp | Start Chrony"])
    self.assertEqual(tasks["ntp | Install Chrony"]["ansible.builtin.apt"]["name"], "chrony")
    self.assertEqual(tasks["ntp | Install Chrony"]["register"], "__raspberrypi_chrony")
    tpl = tasks["ntp | Configure NTP servers"]
    self.assertEqual(tpl["ansible.builtin.template"]["dest"], "/etc/chrony/sources.d/ntp.sources")
    self.assertEqual(tpl["notify"], "Restart chrony")
    start = tasks["ntp | Start Chrony"]["ansible.builtin.systemd"]
    self.assertEqual((start["name"], start["enabled"], start["state"]), ("chrony", True, "started"))
    for name in ("ntp | Configure NTP servers", "ntp | Start Chrony"):
        self.assertEqual(tasks[name]["when"], "not (ansible_check_mode and __raspberrypi_chrony is changed)")

def test_handlers(self):
    names = [h["name"] for h in yaml.safe_load(HANDLERS.read_text())]
    self.assertIn("Restart chrony", names)
    self.assertNotIn("Restart systemd-timesyncd", names)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --with pytest --with ansible-core pytest tests/test_raspberrypi_ntp.py -v`
Expected: FAIL（`KeyError: 'raspberrypi_ntp_servers'` など）

- [ ] **Step 3: Implement**

`vars/main.yml` に `raspberrypi_ntp_servers` を置く。template は先頭に `{{ ansible_managed | comment }}`、各サーバーを `server <name> iburst` で出す。`ntp.yml` をテストどおりの 3 タスクに置き換え、check mode の `when` には「未導入のホストでは dry run で chrony の設定ディレクトリと unit がない」趣旨のコメントを付ける。handlers の `Restart systemd-timesyncd` を `Restart chrony`（systemd、`state: restarted`）に置き換える。

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run --with pytest --with ansible-core pytest tests/test_raspberrypi_ntp.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add roles/raspberrypi tests/test_raspberrypi_ntp.py
git commit -m "feat(raspberrypi): synchronize time with Chrony"
```

### Task 6: 24.04 の実機で確かめる

**Files:** なし（必要な修正は該当タスクのファイルへ）

- [ ] **Step 1: 静的検査**

Run: `git add -A && uvx --with pre-commit-uv==4.3.0 pre-commit@4.6.2 run --all-files --show-diff-on-failure` と `uv run --with pytest --with ansible-core pytest tests`
Expected: どちらも終了コード 0。フックが整形したファイルはコミットする。

- [ ] **Step 2: Raspberry Pi ホストの check**

Run: worktree から `direnv exec /Volumes/ExternalHD/git/ansible-playbooks ansible-playbook home-secondary.yml --check --diff --tags raspberrypi_ntp,raspberrypi_nvme,mhz19_serial,zabbix_agent_package` と、home-primary.yml で同じタグに `httpd_php,zabbix_server_package,zabbix_bridge_adapter_package` を足したもの
Expected: 終了コード 0。差分は chrony の導入、sources ファイル、PCRE JIT 設定だけ。cmdline.txt は変化なし。

- [ ] **Step 3: cloud_workstation の check**

Run: `direnv exec /Volumes/ExternalHD/git/ansible-playbooks ansible-playbook cloud-workstation.yml --check --diff --tags database_client_mysql,zabbix_agent_package`
Expected: 終了コード 0、changed=0

- [ ] **Step 4: apply と 2 回目の apply**

Step 2 と 3 のコマンドを `--check` なしで実行し、続けてもう一度実行する。
Expected: 1 回目は終了コード 0、2 回目は changed=0。Raspberry Pi で `chronyc sources` に 2 台のサーバーがあり、`timedatectl show -p NTPSynchronized` が `yes`、`php -r 'echo ini_get("pcre.jit");'` が `0`。

- [ ] **Step 5: mysql-apt-config の再構成を確かめる**

cloud_workstation で `sudo dpkg-reconfigure -f noninteractive mysql-apt-config` を一度実行し、`/etc/apt/sources.list.d/mysql.list` の更新時刻が変わり、内容が `noble` のままであることを確かめる。
Expected: 再構成が終了コード 0 で、mysql.list の 4 行が変わらない。
