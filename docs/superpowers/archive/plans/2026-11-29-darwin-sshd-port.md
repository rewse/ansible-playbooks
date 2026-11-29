# 個人用 Mac の SSH を 31022 番で公開する実装計画

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** youth が 31022 番だけで SSH を受け付け、家の中でも外でも `youth.rewse.jp:31022` に IPv4 と IPv6 でつながるようにする。

**Architecture:** darwin ロールの `sshd` コンポーネントに、Apple の `ssh.plist` と同じプログラムを 31022 番のソケットで起動する LaunchDaemon `jp.rewse.sshd` を足す。plist は、become なしの check mode で差分を見て、違うときだけ become して置き、launchd に読み込み直す。22 番はリモートログインを手でオフにして閉じる。UDM、Route 53、ホームゲートウェイは手作業か API で設定し、Ansible では管理しない。

**Tech Stack:** Ansible（`template`、`command`、`file`）、launchd（`launchctl`）、pytest + unittest、PyYAML、Jinja2、plistlib、UniFi Site Manager API、AWS CLI（Route 53）。

**Spec:** `docs/superpowers/archive/specs/2026-11-29-darwin-sshd-port-design.md`

## Global Constraints

- 作業は worktree `.worktrees/darwin-sshd-port`（ブランチ `feat/darwin-sshd-port`）で行う。playbook は `direnv exec /Volumes/ExternalHD/git/ansible-playbooks ansible-playbook ...` で流す。
- ポートは `31022`。インベントリ変数 `darwin_sshd_port` で持ち、`inventory/group_vars/darwin_personal/darwin.yml` にだけ書く。
- LaunchDaemon のラベルは `jp.rewse.sshd`、置き場所は `/Library/LaunchDaemons/jp.rewse.sshd.plist`（owner `root`、group `wheel`、mode `"0644"`）。
- plist が起動するのは `/usr/libexec/sshd-keygen-wrapper`（`ProgramArguments` は `["sshd-keygen-wrapper"]`）。`inetdCompatibility` は `Wait = false`。Bonjour での告知はしない。
- 変更がない実行では become しない。become が要る実行（plist が違うときの check mode と適用）は `-K` が要り、エージェントは答えられないので、ユーザーに頼む。
- タスク名は `sshd | <命令形>`、変数は `darwin_sshd_`、register は `__darwin_sshd_` で始める。
- UDM、Route 53、ホームゲートウェイへの書き込みは、その都度ユーザーの確認を取ってから行う。公開リポジトリなので、WAN の IP、IPv6 アドレス、MAC アドレスはコミットに書かない。

## Review Focus

- 変数を消したホストで plist が残り、31022 番が開いたままになる。launchd から外して消す（Task 1 のテスト `test_daemon_is_removed_without_a_port`）。
- plist を書き換えても、launchd は読み込み済みの古い定義で動き続ける。変わったときは外してから読み込み直す（Task 1 のテスト `test_daemon_is_reloaded_after_a_change`）。
- 壊れた plist を置くと読み込めない。置く前に `plutil -lint` で検証する（Task 1 のテスト `test_daemon_is_copied_only_when_it_differs`）。
- 会社の Mac では、読むだけのタスク以外は何もしない（Task 1 のテスト `test_only_the_personal_mac_sets_a_port`）。
- 鍵認証だけにする設定が 31022 番にも効く。パスワード認証だけの接続が拒否されることを実機で見る（Task 2 の Step 4）。

---

### Task 1: sshd コンポーネントに LaunchDaemon を足す

**Files:**
- Create: `roles/darwin/templates/jp.rewse.sshd.plist.j2`
- Modify: `roles/darwin/tasks/sshd.yml`（既存の 3 タスクの後ろ）、`roles/darwin/vars/main.yml`、`roles/darwin/defaults/main.yml`、`inventory/group_vars/darwin_personal/darwin.yml`
- Test: `tests/test_darwin_sshd.py`

**Interfaces:**
- Consumes: 既存の `sshd` コンポーネント（タグ `darwin_sshd`）と、テストのヘルパー `tasks()`、`task(name)`、`when_text(t)`。
- Produces: インベントリ変数 `darwin_sshd_port`、定数 `darwin_sshd_daemon_label`（`jp.rewse.sshd`）と `darwin_sshd_daemon_path`（`/Library/LaunchDaemons/jp.rewse.sshd.plist`）。

- [ ] **Step 1: 鍵のタスクだけを対象にするよう、既存のテストを直す**

`test_every_task_skips_without_keys` を `test_key_tasks_skip_without_keys` に改名する。対象は、名前が `sshd | Check key-only configuration`、`sshd | Copy key-only configuration`、`sshd | Authorize keys` の 3 タスクだけにする。

- [ ] **Step 2: 失敗するテストを書く**

`tests/test_darwin_sshd.py` に、テンプレートを描画するヘルパー `render_daemon(port: int) -> dict` を足す。`jinja2.Environment` に、`comment` フィルターの代わりとして `lambda s, style: f"<!-- {s} -->"` を登録する。そのうえで `ansible_managed="Ansible managed"`、`darwin_sshd_daemon_label="jp.rewse.sshd"`、`darwin_sshd_port=port` で描画し、`plistlib.loads` の結果を返す。

```python
TEMPLATE = ROLE / "templates" / "jp.rewse.sshd.plist.j2"

def test_daemon_listens_on_the_configured_port(self):
    plist = render_daemon(31022)
    self.assertEqual(plist["Label"], "jp.rewse.sshd")
    self.assertEqual(plist["Program"], "/usr/libexec/sshd-keygen-wrapper")
    self.assertEqual(plist["ProgramArguments"], ["sshd-keygen-wrapper"])
    self.assertEqual(plist["inetdCompatibility"], {"Wait": False})
    self.assertEqual(plist["Sockets"]["Listeners"], {"SockServiceName": "31022"})

def test_template_names_its_manager(self):
    self.assertIn("{{ ansible_managed | comment('xml') }}", TEMPLATE.read_text().splitlines()[2])

def test_daemon_constants(self):
    names = yaml.safe_load((ROLE / "vars" / "main.yml").read_text())
    self.assertEqual(names["darwin_sshd_daemon_label"], "jp.rewse.sshd")
    self.assertEqual(names["darwin_sshd_daemon_path"], "/Library/LaunchDaemons/jp.rewse.sshd.plist")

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
            ("jp.rewse.sshd.plist.j2", "{{ darwin_sshd_daemon_path }}", "root", "wheel", "0644"),
        )
    self.assertEqual(module["validate"], "/usr/bin/plutil -lint %s")
    self.assertEqual(copy["register"], "__darwin_sshd_daemon_copy")

def test_daemon_state_is_read_without_root(self):
    state = task("sshd | Check launch daemon state")
    self.assertEqual(state["ansible.builtin.command"]["argv"], ["launchctl", "print", "system/{{ darwin_sshd_daemon_label }}"])
    self.assertNotIn("become", state)
    self.assertIs(state["check_mode"], False)
    self.assertIs(state["changed_when"], False)
    self.assertIs(state["failed_when"], False)
    self.assertEqual(state["register"], "__darwin_sshd_daemon_state")

def test_daemon_is_reloaded_after_a_change(self):
    unload = task("sshd | Unload launch daemon")
    self.assertEqual(unload["ansible.builtin.command"]["argv"], ["launchctl", "bootout", "system/{{ darwin_sshd_daemon_label }}"])
    self.assertIn("__darwin_sshd_daemon_state.rc == 0", when_text(unload))
    self.assertIn("__darwin_sshd_daemon_copy is changed", when_text(unload))
    self.assertIn("darwin_sshd_port is not defined", when_text(unload))
    load = task("sshd | Load launch daemon")
    self.assertEqual(load["ansible.builtin.command"]["argv"], ["launchctl", "bootstrap", "system", "{{ darwin_sshd_daemon_path }}"])
    self.assertIn("darwin_sshd_port is defined", when_text(load))
    self.assertIn("__darwin_sshd_daemon_state.rc != 0", when_text(load))
    self.assertIn("__darwin_sshd_daemon_copy is changed", when_text(load))
    for t in (unload, load):
        self.assertTrue(t["become"])
        self.assertIs(t["changed_when"], True)
    names = [t["name"] for t in tasks()]
    self.assertLess(names.index("sshd | Unload launch daemon"), names.index("sshd | Load launch daemon"))

def test_daemon_is_removed_without_a_port(self):
    stat = task("sshd | Check launch daemon file")
    self.assertEqual(stat["ansible.builtin.stat"]["path"], "{{ darwin_sshd_daemon_path }}")
    self.assertEqual(stat["register"], "__darwin_sshd_daemon_file")
    remove = task("sshd | Remove launch daemon")
    self.assertEqual(remove["ansible.builtin.file"], {"path": "{{ darwin_sshd_daemon_path }}", "state": "absent"})
    self.assertTrue(remove["become"])
    self.assertIn("darwin_sshd_port is not defined", when_text(remove))
    self.assertIn("__darwin_sshd_daemon_file.stat.exists", when_text(remove))
    self.assertEqual([t["name"] for t in tasks()][-1], "sshd | Remove launch daemon")

def test_only_the_personal_mac_sets_a_port(self):
    personal = REPO_ROOT / "inventory" / "group_vars" / "darwin_personal" / "darwin.yml"
    self.assertEqual(yaml.safe_load(personal.read_text())["darwin_sshd_port"], 31022)
    for path in (REPO_ROOT / "inventory").rglob("*.yml"):
        if path != personal:
            self.assertNotIn("darwin_sshd_port", path.read_text())
```

- [ ] **Step 3: テストが失敗することを確かめる**

Run: `uv run --with pytest --with ansible-core pytest tests/test_darwin_sshd.py -v`
Expected: 新しい 8 件が FAIL（`FileNotFoundError` のテンプレート、`KeyError: 'darwin_sshd_daemon_label'`、`StopIteration` のタスク名、`KeyError: 'darwin_sshd_port'`）。改名した `test_key_tasks_skip_without_keys` を含む既存の 8 件は PASS。

- [ ] **Step 4: テンプレート `roles/darwin/templates/jp.rewse.sshd.plist.j2` を書く**

形は `roles/restic/templates/jp.rewse.restic-s3-check.plist.j2` と同じにする。1 行目は XML 宣言、2 行目は DOCTYPE、3 行目は `{{ ansible_managed | comment('xml') }}` にする。キーは `Label`、`Program`、`ProgramArguments`、`inetdCompatibility`、`Sockets`（`Listeners` の `SockServiceName` に、文字列の `{{ darwin_sshd_port }}`）、`StandardErrorPath`（`/dev/null`）。これらは Global Constraints の値どおりに書く。

- [ ] **Step 5: 定数と変数を足す**

`roles/darwin/vars/main.yml` の `darwin_sshd_config_path` の次に、`darwin_sshd_daemon_label: jp.rewse.sshd` と `darwin_sshd_daemon_path: /Library/LaunchDaemons/jp.rewse.sshd.plist` を足す。

`roles/darwin/defaults/main.yml` の鍵の説明の次に、`# darwin_sshd_port: 31022` をコメントで足す。添える説明は「設定すると、この番号で SSH を受ける LaunchDaemon を置く。消すと、LaunchDaemon を外して削除する」。

`inventory/group_vars/darwin_personal/darwin.yml` の `darwin_sshd_authorized_keys` の前に、`darwin_sshd_port: 31022` を足す。

- [ ] **Step 6: `roles/darwin/tasks/sshd.yml` にタスクを足す**

既存の 3 タスクの後ろに、次の順で足す。

1. `sshd | Check launch daemon file`：`stat`（`get_checksum: false`）
2. `sshd | Check launch daemon`：テンプレートを置く `template` を `check_mode: true` で流す。`darwin_sshd_port is defined` のときだけ
3. `sshd | Check launch daemon state`：`launchctl print` を `command` で流す
4. `sshd | Copy launch daemon`：同じ `template` を become して流し、`validate` を付ける
5. `sshd | Unload launch daemon`：`when` は `__darwin_sshd_daemon_state.rc == 0` かつ（`__darwin_sshd_daemon_copy is changed` または `darwin_sshd_port is not defined`）
6. `sshd | Load launch daemon`：`when` は `darwin_sshd_port is defined` かつ（`__darwin_sshd_daemon_state.rc != 0` または `__darwin_sshd_daemon_copy is changed`）
7. `sshd | Remove launch daemon`

`__darwin_sshd_daemon_copy` は、port がないホストでは skip されて `changed` を持たない。そのため、`is changed` が skip を false として扱うことに頼ってよい。

タスクの前には次のコメントを置く。

- `/Library/LaunchDaemons` は root が要るので、先に become なしの check mode で比べる。
- Apple の `com.openssh.sshd` は 22 番固定で SIP に守られているので、別の番号はこの LaunchDaemon で受ける。

`command` のタスクには「launchd を扱う module はない」とコメントを付ける。`community.general.launchd` は状態を見るだけでも root を要するので使わない。

- [ ] **Step 7: テストが通ることを確かめる**

Run: `uv run --with pytest --with ansible-core pytest tests/test_darwin_sshd.py -v`
Expected: 16 件すべて PASS

- [ ] **Step 8: lint を通す**

Run: `git add -A && uvx --with pre-commit-uv==4.3.0 pre-commit@4.6.2 run --all-files --show-diff-on-failure`
Expected: exit 0。直されたファイルがあれば、もう一度 `git add` して流す。

- [ ] **Step 9: コミットする**

```bash
git add roles/darwin tests/test_darwin_sshd.py inventory/group_vars/darwin_personal/darwin.yml
git commit -m "feat(darwin): serve SSH on a configurable port through a launch daemon"
```

### Task 2: youth に反映して、22 番を閉じる

**Files:** なし（実機の作業）

- [ ] **Step 1: check を頼む**

ユーザーに、ターミナルで次を流してもらう。
`cd /Volumes/ExternalHD/git/ansible-playbooks/.worktrees/darwin-sshd-port && direnv exec /Volumes/ExternalHD/git/ansible-playbooks ansible-playbook darwin-personal.yml --check --diff --tags darwin_sshd -K`
Expected: exit 0。changed は `Check launch daemon` と `Copy launch daemon` だけで、差分は plist の新規作成だけ。`Load launch daemon` は check mode なので skip。

- [ ] **Step 2: 適用を頼む**

同じコマンドを、`--check --diff` を外して流してもらう。
Expected: exit 0。`Copy launch daemon` と `Load launch daemon` が changed。

- [ ] **Step 3: 31022 番で受けることを確かめる**

Run: `nc -z -G 3 localhost 31022; echo $?`
Expected: `0`

- [ ] **Step 4: 31022 番で鍵しか受け付けないことを確かめる**

Run: `ssh -v -p 31022 -o BatchMode=yes -o PubkeyAuthentication=no tats@localhost true 2>&1 | rg 'Authentications that can continue|Permission denied'`
Expected: `Authentications that can continue: publickey` と `Permission denied (publickey)`

- [ ] **Step 5: リモートログインのオフを頼む**

ユーザーに、システム設定 → 一般 → 共有 → リモートログインをオフにしてもらう。

- [ ] **Step 6: 22 番が閉じ、31022 番が残ることを確かめる**

Run: `nc -z -G 3 localhost 22; echo "22: $?"; nc -z -G 3 localhost 31022; echo "31022: $?"`
Expected: `22: 1` と `31022: 0`

- [ ] **Step 7: 2 回目が become なしで `changed=0` になることを確かめる**

Run: `direnv exec /Volumes/ExternalHD/git/ansible-playbooks ansible-playbook darwin-personal.yml --tags darwin_sshd`
Expected: exit 0、`changed=0`

### Task 3: 家の外から届く経路を作る

**Files:** なし（UDM、Route 53、ホームゲートウェイの作業）

**Interfaces:**
- Consumes: Task 2 で 31022 番が開いた youth。
- Produces: `youth.rewse.jp` の A と AAAA、UDM の DHCP 予約、ポート転送「youth: SSH」、ファイアウォールポリシー「PortForward Allow [Youth: SSH]」、ホームゲートウェイの IPv6 ホスト公開設定。

- [ ] **Step 1: 値を集める**

次の 4 つの値を集める。どれもコミットには書かない。

- 有線（en0）の MAC アドレス（`networksetup -getmacaddress en0`）
- 有線の LAN アドレス（`ipconfig getifaddr en0`）
- 有線の安定 IPv6 アドレス（`ifconfig en0` のうち、`autoconf secured` で `temporary` が付かないもの）
- WAN のアドレス（Route 53 の `fox.rewse.jp` の A と同じ値）

- [ ] **Step 2: UDM の既存の形を読む**

API キーは `direnv exec /Volumes/ExternalHD/git/ansible-playbooks op read "op://ansible/bvdayezevkxx6kmhjc3kmug7u4/credential"` で読む。Site Manager の connector を通して、次を GET する。

- 「fox: SSH」のポート転送（`api/s/default/rest/portforward`）
- 「PortForward Allow [Fox: SSH]」のポリシーとその traffic matching list（`integration/v1/sites/{siteId}/firewall/policies`、`traffic-matching-lists`）
- youth の有線のクライアント（`api/s/default/rest/user`）

Expected: fox の分の形がわかり、それを写せば youth の分が作れる。

- [ ] **Step 3: UDM への書き込みの確認を取る**

作る 4 つのオブジェクトの中身を、ユーザーに見せて確認を取る。

- youth の有線クライアントの `use_fixedip` と `fixed_ip`
- ポート転送「youth: SSH」：WAN 31022 → 有線の LAN アドレス:31022、TCP、送信元の制限なし
- traffic matching list「youth」：有線の安定 IPv6 アドレス 1 件
- ポリシー「PortForward Allow [Youth: SSH]」：fox の分の宛先を youth と 31022 に変えたもの

- [ ] **Step 4: UDM に書き込む**

確認が取れたら、Step 3 の 4 つを作る。legacy のオブジェクトは丸ごと置き換わるので、更新するときは読んだオブジェクトに変更を加えて送り返す。
Expected: どの API も 200 を返し、GET し直すと Step 3 の中身になっている。

- [ ] **Step 5: Route 53 への書き込みの確認を取る**

`youth.rewse.jp` の A（WAN のアドレス、TTL 300）と AAAA（有線の安定 IPv6 アドレス、TTL 300）を、ユーザーに見せて確認を取る。

- [ ] **Step 6: Route 53 に書き込む**

公開ゾーン `Z34LVKL0P9KD74` に、既定のプロファイルで `aws route53 change-resource-record-sets` を使って `CREATE` する。
Expected: `aws route53 get-change` が `INSYNC` になる。`aws route53 test-dns-answer --hosted-zone-id Z34LVKL0P9KD74 --record-name youth.rewse.jp --record-type A`（と `AAAA`）が新しい値を返す。家の中のリゾルバーは UDM が答えるので、確認には使わない。

- [ ] **Step 7: ホームゲートウェイの設定を頼む**

ユーザーに、au のホームゲートウェイの「IPv6 ホスト公開設定」に、有線の安定 IPv6 アドレスの TCP 31022 番を足してもらう。

- [ ] **Step 8: alfa から IPv4 でつながることを確かめる**

Run: `ssh alfa.rewse.jp 'nc -z -w 5 <WAN のアドレス> 31022; echo $?'`
Expected: `0`

- [ ] **Step 9: alfa から IPv6 でつながることを確かめる**

Run: `ssh alfa.rewse.jp 'nc -6 -z -w 5 <有線の安定 IPv6 アドレス> 31022; echo $?'`
Expected: `0`

alfa のリゾルバーは fox の AAAA を返さないので、リテラルのアドレスを使う。

- [ ] **Step 10: 家の中から名前でつながることを確かめる**

Run: `ssh -v -p 31022 -o BatchMode=yes -o PubkeyAuthentication=no tats@youth.rewse.jp true 2>&1 | rg 'Connection established|Permission denied'`
Expected: `Connection established` と `Permission denied (publickey)`（名前で 31022 番の sshd に届き、鍵しか受け付けない）

- [ ] **Step 11: Rex の接続先の書き換えを頼む**

ユーザーに、iPhone と iPad の Rex の接続先を `youth.rewse.jp:31022` に変え、モバイル回線からつながることを確かめてもらう。

### Task 4: マージする

- [ ] **Step 1: 全体の検証を流す**

Run: `uvx --with pre-commit-uv==4.3.0 pre-commit@4.6.2 run --all-files --show-diff-on-failure && uv run --with pytest --with ansible-core pytest tests`
Expected: exit 0

- [ ] **Step 2: spec と plan をアーカイブに移す**

`docs/superpowers/specs/2026-11-29-darwin-sshd-port-design.md` と `docs/superpowers/plans/2026-11-29-darwin-sshd-port.md` を、`git mv` で `docs/superpowers/archive/specs/` と `docs/superpowers/archive/plans/` に移してコミットする。

- [ ] **Step 3: push と PR の確認を取る**

ユーザーの確認を取ってから push し、PR を作る。PR のタイトルは `feat(darwin): publish SSH on port 31022 on the personal Mac` にする。CI が通ったら squash でマージする。
