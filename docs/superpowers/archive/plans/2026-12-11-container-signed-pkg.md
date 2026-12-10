# container を Apple の署名付き pkg で入れる Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** darwin ロールで `container` を Homebrew の formula から Apple の署名付き pkg（`aged_release` で解決）に切り替え、キーチェーンのエラーなしでレジストリに push と pull ができるようにする。

**Architecture:** 新しいコンポーネント `roles/darwin/tasks/container.yml` が、公開から 4 日たったリリースの pkg を sha256 付きでダウンロードし、入っている版（`pkgutil`）と違うときだけ、become が使えるかを確かめ、サービスを止めてから `installer` を become で実行する。起動し直しはせず、止めたときは手で起動するよう知らせる（youth のラッパーが `--app-root` を足すため。Task 4）。最後に Homebrew の formula と古い pkg を消す。`darwin_packages` からは `container` を外す。

**Tech Stack:** Ansible（`community.general.homebrew`、`ansible.builtin.get_url`、`ansible.builtin.command`）、`aged_release` lookup、pytest と unittest の契約テスト。

**Spec:** `docs/superpowers/archive/specs/2026-12-11-container-signed-pkg-design.md`

## Global Constraints

- lookup の term は `github-release:apple/container`、asset は `container-{version}-installer-signed.pkg`。
- pkg の識別子は `com.apple.container-installer`。PackageInfo の version はリリースのタグ（例 `1.7.1`）と同じ。
- pkg は `~/Library/Caches/`（`{{ ansible_facts['env']['HOME'] }}/Library/Caches/`）に、lookup の URL の basename で置く。
- playbook は `container system start` を実行しない（Task 4）。止めるときは PATH の `container` を使う（切り替えの初回は Homebrew 版が動いているため。youth ではラッパーが本物の CLI に渡す）。
- 版が変わらない実行では become を使うタスクが動かない。
- check mode では pkg をダウンロードしないので、停止と `installer` を飛ばし、`debug`（`verbosity: 0`）で知らせる。
- `command` のタスクには、モジュールがない理由のコメントと `changed_when` を付ける。
- タスク名は `container | ` で始める命令形にする。
- 検証は `uvx pre-commit run --all-files` と `uv run --with pytest --with ansible-core pytest tests`（AGENTS.md の Validation）。

## Review Focus

- 初めての実行で pkg のレシートがない（`pkgutil` が rc 1 と `No receipt for ...`）。入っている版は空として扱い、インストールに進むこと。Task 1 の `test_install_runs_only_when_the_version_differs` が、比較に使う変数が `default('')` 付きで作られることを確かめる。
- `container system status` は、別の launchd セッションから呼ぶと、apiserver が動いていても `not running` を返すことがある（Kiro の shell で観測した）。playbook は利用者のターミナルから流すので同じセッションになるが、止める前に動いていなかった扱いになっても、インストールと Homebrew 版の削除は進むこと。Task 1 のテスト `test_service_is_restarted_only_when_it_was_running`（Task 4 で `test_service_is_stopped_only_when_it_was_running` に置き換え）で確かめる。
- check mode で pkg がないまま `installer` が走ると失敗する。Task 1 の `test_install_skips_check_mode` が、停止とインストールに `not ansible_check_mode` があることを確かめる。
- playbook が `/usr/local/bin/container system start` を直接呼ぶと、youth のラッパーを通らず、ExternalHD ではない既定の app root で起動する。Task 4 の `test_playbook_never_starts_the_service` で確かめる。
- 2 回目の実行で `changed=0` にならない（`command` に `changed_when` がない、古い pkg の削除が毎回動くなど）。Task 1 の `test_commands_declare_changed_when` で確かめ、Task 3 の実機の 2 回目で確かめる。
- Homebrew 版を先に消すと、サービスを止める `container` がなくなる。Task 1 の `test_homebrew_formula_is_removed_last` が、Homebrew の削除がインストールより後にあることを確かめる。

---

### Task 1: container コンポーネント

> Task 1 の `container | Start service` と、それを確かめるテストの部分は Task 4 で置き換える。完了済みなので再実行しない（do not execute）。

**Files:**
- Create: `roles/darwin/tasks/container.yml`
- Modify: `roles/darwin/tasks/main.yml`（`package.yml` の import の直後に追加）
- Modify: `roles/darwin/vars/main.yml`（`darwin_packages` から `container` を外す）
- Test: `tests/test_darwin_container.py`

**Interfaces:**
- Consumes: `aged_release` lookup の戻り値 `{version, url, checksum}`。
- Produces: タスク名（テストが名前で引く）と変数。
  - `container | Resolve aged release`: set_fact `__darwin_container`
  - `container | Download installer`: get_url
  - `container | Check installed version`: command `pkgutil --pkg-info com.apple.container-installer`、register `__darwin_container_receipt`
  - `container | Read installed version`: set_fact `__darwin_container_installed`（レシートの `version:` 行の値、なければ `''`）
  - `container | Check service`: command `container system status`、register `__darwin_container_service`
  - `container | Stop service`、`container | Install package`、`container | Start service`: command
  - `container | Report installation deferred in check mode`: debug
  - `container | Find older installers`、`container | Remove older installers`: find と file
  - `container | Remove Homebrew formula`: `community.general.homebrew`

- [ ] **Step 1: Write the failing test**

`tests/test_darwin_container.py` を `tests/test_darwin_sshd.py` と同じ形（`ROLE`、`tasks()`、`task(name)`、`when_text(t)` のヘルパー）で書く。`tasks()` は `roles/darwin/tasks/container.yml` を読む。

```python
class ContainerTest(unittest.TestCase):
    def test_homebrew_formula_is_not_listed(self):
        packages = yaml.safe_load((ROLE / "vars" / "main.yml").read_text())["darwin_packages"]
        self.assertNotIn("container", packages)

    def test_release_is_the_signed_pkg(self):
        fact = task("container | Resolve aged release")["ansible.builtin.set_fact"]
        self.assertIn("'github-release:apple/container'", fact["__darwin_container"])
        self.assertIn("asset='container-{version}-installer-signed.pkg'", fact["__darwin_container"])

    def test_download_checks_the_sha256(self):
        get = task("container | Download installer")["ansible.builtin.get_url"]
        self.assertEqual(get["url"], "{{ __darwin_container.url }}")
        self.assertEqual(get["checksum"], "{{ __darwin_container.checksum }}")
        self.assertEqual(
            get["dest"],
            "{{ ansible_facts['env']['HOME'] }}/Library/Caches/{{ __darwin_container.url | basename }}",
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
        self.assertIn("__darwin_container_receipt.stdout", read["__darwin_container_installed"])
        self.assertIn("default('')", read["__darwin_container_installed"])
        install = task("container | Install package")
        self.assertTrue(install["become"])
        self.assertEqual(
            install["ansible.builtin.command"]["argv"][:2], ["installer", "-pkg"]
        )
        self.assertEqual(install["ansible.builtin.command"]["argv"][-2:], ["-target", "/"])
        self.assertIn("__darwin_container_installed != __darwin_container.version", when_text(install))

    def test_only_the_install_uses_become(self):
        for t in tasks():
            if t["name"] != "container | Install package":
                self.assertNotIn("become", t, t["name"])

    def test_install_skips_check_mode(self):
        for name in ("container | Stop service", "container | Install package", "container | Start service"):
            self.assertIn("not ansible_check_mode", when_text(task(name)), name)
        report = task("container | Report installation deferred in check mode")
        self.assertEqual(report["ansible.builtin.debug"]["verbosity"], 0)
        self.assertIn("ansible_check_mode", when_text(report))

    def test_service_is_restarted_only_when_it_was_running(self):
        check = task("container | Check service")
        self.assertEqual(check["ansible.builtin.command"]["argv"], ["container", "system", "status"])
        self.assertIs(check["failed_when"], False)
        self.assertIs(check["check_mode"], False)
        for name in ("container | Stop service", "container | Start service"):
            self.assertIn("__darwin_container_service.rc == 0", when_text(task(name)), name)
            # Without the version check first, a run with nothing to install reads
            # the rc of a skipped task.
            self.assertEqual(
                task(name)["when"][0],
                "__darwin_container_installed != __darwin_container.version",
                name,
            )
        self.assertEqual(
            task("container | Stop service")["ansible.builtin.command"]["argv"],
            ["container", "system", "stop"],
        )
        self.assertEqual(
            task("container | Start service")["ansible.builtin.command"]["argv"],
            ["/usr/local/bin/container", "system", "start"],
        )
        self.assertNotIn("__darwin_container_service", when_text(task("container | Install package")))

    def test_commands_declare_changed_when(self):
        for t in tasks():
            if "ansible.builtin.command" in t:
                self.assertIn("changed_when", t, t["name"])

    def test_tasks_run_in_order(self):
        names = [t["name"] for t in tasks()]
        self.assertLess(names.index("container | Check service"), names.index("container | Stop service"))
        self.assertLess(names.index("container | Stop service"), names.index("container | Install package"))
        self.assertLess(names.index("container | Install package"), names.index("container | Start service"))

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
        self.assertEqual(imports[names.index("container.yml")]["tags"], ["darwin_container", "update"])
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --with pytest --with ansible-core pytest tests/test_darwin_container.py -v`
Expected: FAIL。`container.yml` がないので `FileNotFoundError`、`test_homebrew_formula_is_not_listed` は `AssertionError: 'container' unexpectedly found`。

- [ ] **Step 3: Implement the component**

- `roles/darwin/vars/main.yml`: `darwin_packages` から `- container` の行を消す。
- `roles/darwin/tasks/main.yml`: `Import package tasks` の直後に `Import container tasks`（`ansible.builtin.import_tasks: container.yml`、tags `darwin_container` と `update`）を足す。
- `roles/darwin/tasks/container.yml`: Interfaces の順にタスクを書く。手本は `roles/ubuntu/tasks/hugo.yml`（lookup、get_url、古いアーカイブの削除）と `roles/darwin/tasks/security.yml`（check mode の扱い）。
  - 冒頭のコメントに、Homebrew 版はアドホック署名で、`container-core-images` がキーチェーンの認証情報を読めない（`-25308`）ため、Apple の README が案内する署名付き pkg を入れると書く。
  - `Read installed version` は `regex_search('^version: (.+)$', '\\1', multiline=True)` の結果の先頭を取り、マッチしないときは `''` にする（`default('')`）。
  - `Check service` は `when: __darwin_container_installed != __darwin_container.version` にし、`changed_when: false`、`failed_when: false`、`check_mode: false`。
  - `Stop service` と `Start service` の `when` は、版の比較、`__darwin_container_service.rc == 0`、`not ansible_check_mode` の 3 つをこの順のリストで書く。版が同じ実行では `Check service` が飛んで `__darwin_container_service` に rc がないので、版の比較を先頭に置いて残りを評価させない。`Install package` は版の比較と `not ansible_check_mode`。どれも `changed_when: true`。
  - `installer` の argv は `["installer", "-pkg", "<dest のパス>", "-target", "/"]`。コメントに、`/usr/local` へ書くので root が要り、版が違うときだけ動くので普段の実行は become のパスワードを求めないこと、更新には `-K` が要ることを書く。
  - `Report installation deferred in check mode` は `when: ansible_check_mode`、`verbosity: 0`。
  - `Find older installers` は `paths` が `~/Library/Caches`、`patterns: container-*-installer-signed.pkg`、`excludes` に今の basename。`Remove older installers` は `hugo.yml` と同じ形。
  - `Remove Homebrew formula` は `name: container`、`state: absent`、`update_homebrew: false`。コメントに、全 Mac で消えたらこのタスクを削除すると書く。

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run --with pytest --with ansible-core pytest tests/test_darwin_container.py -v`
Expected: PASS（13 件）

- [ ] **Step 5: Run the full validation**

Run: `git add -A && uvx pre-commit run --all-files` の後に `uv run --with pytest --with ansible-core pytest tests`
Expected: pre-commit はすべて Passed（ansible-lint を含む）、pytest はすべて PASS。hooks が直したファイルがあれば含める。

- [ ] **Step 6: Commit**

```bash
git add roles/darwin/tasks/container.yml roles/darwin/tasks/main.yml roles/darwin/vars/main.yml tests/test_darwin_container.py
git commit -m "fix(darwin): install container from Apple's signed pkg"
```

### Task 2: check mode での確認

**Files:** なし（実行のみ）

**Interfaces:**
- Consumes: Task 1 のコンポーネント。

- [ ] **Step 1: Confirm the checkout is current**

Run: `git -P fetch && git -P log --oneline HEAD..origin/main`
Expected: 出力なし。あれば rebase してから進める。

- [ ] **Step 2: Run the component in check mode on youth**

Run（worktree から）: `OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES direnv exec /Volumes/ExternalHD/git/ansible-playbooks ansible-playbook darwin-personal.yml --tags darwin_container --check --diff`
Expected: exit 0。`container | Resolve aged release` が `1.7.1` 以降を返し、`Report installation deferred in check mode` が出て、`Remove Homebrew formula` が changed。become のパスワードは求められない。

### Task 3: 適用と確認（利用者が流す）

**Files:** なし

- [ ] **Step 1: Hand the apply command to the user**

利用者に、ターミナルで次を流してもらう（`installer` に sudo が要り、エージェントの shell には TTY がない）。

```bash
cd ~/git/ansible-playbooks/.worktrees/container-signed-pkg
direnv exec /Volumes/ExternalHD/git/ansible-playbooks ansible-playbook darwin-personal.yml --tags darwin_container -K
```

Expected: exit 0。`Install package` と `Remove Homebrew formula` が changed。

- [ ] **Step 2: Verify the installed binary**

Run: `command -v container && codesign -dv "$(command -v container)" 2>&1 | rg TeamIdentifier && brew list --formula | rg -x container`
Expected: `/usr/local/bin/container`、`TeamIdentifier=UPBK2H6LZM`、最後の `rg` は何も出さない（rc 1）。

- [ ] **Step 3: Hand the keychain cleanup to the user**

利用者に、キーチェーンアクセスで `public.ecr.aws` を検索して Homebrew 版が作った項目を消し、ターミナルで次を流してもらう。

```bash
container system start
aws --profile rewse-blog-deploy --region us-east-1 ecr-public get-login-password | container registry login --username AWS --password-stdin public.ecr.aws
```

Expected: `Login succeeded`

- [ ] **Step 4: Verify the keychain read with a pull**

Run: `container image pull --platform linux/amd64 public.ecr.aws/v5r5z4u0/amplify-hugo-vips:v10`
Expected: exit 0、`error querying keychain` が出ない。失敗したら spec の「適用と確認」にある切り戻し（`/usr/local/bin/uninstall-container.sh -k`、revert、Homebrew 版に戻す）を利用者に提案して止まる。

- [ ] **Step 5: Verify the second run**

Run: `OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES direnv exec /Volumes/ExternalHD/git/ansible-playbooks ansible-playbook darwin-personal.yml --tags darwin_container`
Expected: exit 0、`changed=0`、become のパスワードを求めない。

- [ ] **Step 6: Note the business Mac**

7cf34ded5d65 では、同じ手順（`darwin-business.yml` の `--tags darwin_container -K`、キーチェーンの掃除、ログイン、pull）を利用者が流すと伝える。

- [ ] **Step 7: Open the pull request**

push と PR の作成は、利用者が言葉で許可してから別々のコマンドで行う。マージのとき、spec と plan を `docs/superpowers/archive/` に移す。

### Task 4: 起動し直しをやめる（設計変更）

Task 3 の Step 1 の後に見つかった変更。youth の chezmoi のラッパー `~/.local/bin/container` は `system start` に ExternalHD の `--app-root` を足すが、`container | Start service` は `/usr/local/bin/container` を直接呼ぶので、既定の app root で起動してしまう。ラッパーのパスの修正は rewse/dotfiles `41166a9` で済んでいる。この Task は Task 3 の Step 2 より前に実行する。

**Files:**
- Modify: `roles/darwin/tasks/container.yml`（`container | Start service` を消し、`container | Report stopped service` を足す）
- Test: `tests/test_darwin_container.py`

**Interfaces:**
- Consumes: Task 1 の `__darwin_container_installed`、`__darwin_container.version`、`__darwin_container_service`。
- Produces: タスク `container | Report stopped service`（`ansible.builtin.debug`）。`container | Start service` はなくなる。

- [ ] **Step 1: Write the failing tests**

`tests/test_darwin_container.py` を次のように変える。

- `test_service_is_restarted_only_when_it_was_running` を `test_service_is_stopped_only_when_it_was_running` に名前を変え、`Start service` に関する assert を消す。残すのは、`Check service` の argv と `failed_when`、`check_mode`、`Stop service` の `when[0] == VERSION_DIFFERS` と `__darwin_container_service.rc == 0` と argv、`Install package` の `when` に `__darwin_container_service` がないこと。
- `test_install_skips_check_mode` の名前のタプルを `("container | Stop service", "container | Install package")` にする。
- `test_tasks_run_in_order` から `Start service` の比較を消し、`Install package` が `Report stopped service` より前にあることを足す。
- 次の 2 つを足す。

```python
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --with pytest --with ansible-core pytest tests/test_darwin_container.py -q`
Expected: FAIL。`test_playbook_never_starts_the_service` は `['system', 'start'] == ['system', 'start']` で、`test_stopped_service_is_reported` は `StopIteration`、`test_tasks_run_in_order` も `Report stopped service` がないので `ValueError`。

- [ ] **Step 3: Replace Start service with the report in `roles/darwin/tasks/container.yml`**

`container | Start service` とその上のコメントを消し、同じ位置に `container | Report stopped service` を置く。`msg` は「container was stopped for the update. Start it with container system start.」のような 1 文で、`container system start` を含める。`when` は版の比較、`__darwin_container_service.rc == 0`、`not ansible_check_mode` をこの順のリストで書く。上のコメントに、youth のラッパーが `system start` に `--app-root` を足すので playbook からは起動しないことを書く。

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run --with pytest --with ansible-core pytest tests/test_darwin_container.py -q`
Expected: PASS（16 件）

- [ ] **Step 5: Run the full validation and the dry run**

Run: `git add -A && uvx pre-commit run --all-files`、`uv run --with pytest --with ansible-core pytest tests`、Task 2 Step 2 の check mode
Expected: pre-commit はすべて Passed、pytest はすべて PASS、check mode は exit 0 で `changed=0`。youth には 1.7.1 がもう入っているので、版の比較を条件に持つタスクはすべて skip になり、become のパスワードを求めない。

- [ ] **Step 6: Commit**

```bash
git add roles/darwin/tasks/container.yml tests/test_darwin_container.py docs/superpowers/specs/2026-12-11-container-signed-pkg-design.md docs/superpowers/plans/2026-12-11-container-signed-pkg.md
git commit -m "fix(darwin): leave starting container to the user after an update"
```
