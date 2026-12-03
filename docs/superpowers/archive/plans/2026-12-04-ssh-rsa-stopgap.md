# SSH の鍵を RSA-4096 にそろえる Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 個人の鍵、hotel の root の鍵、deploy key、Muse の鍵を RSA-4096 に替え、Mac・Linux・htch-runtime の ssh がホスト鍵に RSA を使うようにし、古い Ed25519 の鍵をすべての登録先から外す。

**Architecture:** 前回の移行と同じく、新しい鍵を全部の登録先に足して確かめてから、古い鍵を外す。ホスト鍵はサーバー側を変えず、クライアントの `HostKeyAlgorithms` で RSA を選ぶ。絞る前に known_hosts に RSA のホスト鍵があるのを確かめる。

**Tech Stack:** 1Password SSH エージェント、chezmoi、OpenSSH クライアント設定、Ansible（`community.crypto.openssh_keypair`、`ansible.posix.authorized_key`）、unittest（chezmoi）、pytest（ansible-playbooks）。

**Spec:** `docs/superpowers/archive/specs/2026-12-04-ssh-rsa-stopgap-design.md`（ansible-playbooks）

## Global Constraints

- ansible-playbooks の作業場所: `/Volumes/ExternalHD/git/ansible-playbooks/.worktrees/ssh-rsa-stopgap`（ブランチ `feat/ssh-rsa-stopgap`）。以下 `$A`。playbook は `direnv exec /Volumes/ExternalHD/git/ansible-playbooks ansible-playbook ...` で流す。
- chezmoi の作業場所: `~/git/chezmoi/.worktrees/ssh-rsa-stopgap`（ブランチ `feat/ssh-rsa-stopgap`、Task 1 で作る）。以下 `$C`。
- 一時ファイル: `RUN=$(mktemp -d /tmp/ssh-rsa.XXXXXX)`。
- 個人の鍵: 1Password の金庫 `chezmoi`、アイテム名 `tats@1password`、RSA-4096。登録するときのコメントと GitHub のタイトルも `tats@1password`。
- hotel の root の鍵: `/root/.ssh/id_rsa_primary`（コメント `root@hotel`）。deploy key: `/root/.ssh/id_rsa_stock_price_fetcher`（コメント `stock-price-fetcher@fox`）。どちらも `type: rsa`、`size: 4096`。
- ホスト鍵の設定: youth と htch-runtime と Linux は `HostKeyAlgorithms rsa-sha2-512,rsa-sha2-256`、corporate Mac（7cf34ded5d65）は `HostKeyAlgorithms ^rsa-sha2-512,rsa-sha2-256`。
- Linux の設定ファイル: ubuntu ロールが置く `/etc/ssh/ssh_config.d/host_key_algorithms.conf`。
- 新しい鍵で動くのを確かめる前に古い鍵を外さない。known_hosts に RSA のホスト鍵があるのを確かめる前に、ホスト鍵の種類を絞らない。
- 外への書き込み（GitHub の鍵、push、マージ）と、Muse への依頼は、その都度ユーザーに確認する。

## Review Focus

- hotel の root の新しい鍵を fox に足す前に古い行を消すと、hotel の同期とフェイルオーバーが止まる。Task 2 では足す・確かめる・消すを別のステップにし、`test_primary_accepts_only_the_rsa_key` で最後の状態を固定する。
- `HostKeyAlgorithms` を絞ったとき、known_hosts に RSA のホスト鍵がない相手には `BatchMode=yes` の接続が通らない。Task 5 の前に Step で全組み合わせを確かめる。
- htch-runtime の `HostKeyAlgorithms` が共通のブロックより後ろにあると、Muse の fox と hotel への接続には効かない。Task 5 の `test_muse_uses_rsa_host_keys` で、Muse の fox と hotel で値を確かめる。
- muse ロールは `exclusive: true` なので、新しい鍵を入れた時点で古い鍵が消える。Muse が新しい鍵を使う設定になる前に流すと、Muse は入れなくなる。Task 4 で順番を守る。
- `agent.toml` から Ed25519 を外すのは最後。先に外すと、まだ RSA を登録していない相手に入れなくなる。

---

### Task 1: 個人の RSA 鍵を作り、全部の登録先に足す

**Files:**
- Modify: `$C/dot_config/private_1Password/private_ssh/private_agent.toml`
- Modify: `$C/tests/test_ssh_key.py`
- Modify: `$A/inventory/group_vars/darwin_personal/darwin.yml`
- Modify: `$A/tests/test_darwin_sshd.py`

**Interfaces:**
- Produces: `$RUN/tats@1password.pub`（公開鍵の末尾にコメント `tats@1password` を付けたもの）。

- [ ] **Step 1: ユーザーに 1Password でアイテムを作ってもらう**

New Item > SSH Key > Add Private Key > Generate New Key > RSA 4096 bits、名前 `tats@1password`、金庫 `chezmoi`。

- [ ] **Step 2: 公開鍵を一時ファイルに書く**

Run: `op read "op://chezmoi/tats@1password/public key"` の出力の末尾に ` tats@1password` を付けて `$RUN/tats@1password.pub` に書き、`ssh-keygen -lf` で確かめる。
Expected: `4096 SHA256:... tats@1password (RSA)`。

- [ ] **Step 3: chezmoi の worktree を作り、失敗するテストを書く**

`git -C ~/git/chezmoi worktree add .worktrees/ssh-rsa-stopgap -b feat/ssh-rsa-stopgap origin/main`。`test_agent_offers_only_the_ed25519_key` を次の形に替える（名前も替える）。

```python
    def test_agent_offers_the_rsa_key_first(self) -> None:
        agent = tomllib.loads(AGENT.read_text())
        self.assertEqual(
            agent["ssh-keys"][0], {"vault": "chezmoi", "item": "tats@1password"}
        )
```

Run: `cd $C && uv run python -m unittest tests.test_ssh_key -v`
Expected: `test_agent_offers_the_rsa_key_first` が FAIL。

- [ ] **Step 4: `agent.toml` の先頭に `tats@1password` のブロックを足す（`id_ed25519` は Task 6 まで残す）**

Run: `cd $C && uv run python -m unittest tests.test_ssh_key -v && env -u OP_SERVICE_ACCOUNT_TOKEN chezmoi apply --source "$C" ~/.config/1Password/ssh/agent.toml && SSH_AUTH_SOCK=~/Library/Group\ Containers/2BUA8C4S2C.com.1password/t/agent.sock ssh-add -l`
Expected: テストは OK。エージェントは RSA 4096 が 1 行目、ED25519 が 2 行目。

- [ ] **Step 5: ユーザーに GitHub に登録してもらい、確かめる**

Settings > SSH and GPG keys > New SSH key、種類 Authentication Key、タイトル `tats@1password`。

Run: `ssh -o IdentitiesOnly=yes -i "$RUN/tats@1password.pub" -T git@github.com`
Expected: `Hi rewse!`。

- [ ] **Step 6: fox・hotel・alfa の ubuntu と sierra の root に足す**

前回の `add-key.sh` と同じ手順で、控え（`authorized_keys.rsa4096-migration`）を取ってから 1 行足す。

Run（ホストごと）: `ssh -o IdentitiesOnly=yes -i "$RUN/tats@1password.pub" -l ubuntu <host> true`、sierra は `-l root`
Expected: 4 台とも終了コード 0。

- [ ] **Step 7: tats に反映する**

Run: `cd $A && direnv exec ... ansible-playbook <home-primary|home-secondary|cloud-workstation>.yml --tags ubuntu_user --diff`
Expected: 3 つとも終了コード 0、差分は RSA の 1 行が増えるだけ。

Run（ホストごと）: `ssh -o IdentitiesOnly=yes -i "$RUN/tats@1password.pub" <host> true`
Expected: 終了コード 0。

- [ ] **Step 8: youth の失敗するテストを書く**

`tests/test_darwin_sshd.py` の `test_only_the_personal_mac_lists_keys` の期待値を `["tats@1password", "tats@local", "rex@atom", "rex@chemical"]` にし、`test_personal_mac_accepts_the_1password_key` を次に替える。

```python
    def test_personal_mac_accepts_the_1password_rsa_key(self):
        keys = yaml.safe_load(PERSONAL.read_text())["darwin_sshd_authorized_keys"]
        self.assertEqual(
            [k.split()[-1] for k in keys if k.startswith("ssh-rsa ")],
            ["tats@1password"],
        )
```

（`PERSONAL` は既存のテストで使っているパスと同じものを、モジュールの定数にまとめる。）

Run: `cd $A && uv run --with pytest --with ansible-core pytest tests/test_darwin_sshd.py -q`
Expected: 2 件 FAIL。

- [ ] **Step 9: `darwin_sshd_authorized_keys` の先頭に `$RUN/tats@1password.pub` の 1 行を足し、youth に反映する**

Run: テスト、続けて `ansible-playbook darwin-personal.yml --tags darwin_sshd --diff`、`ssh -o IdentitiesOnly=yes -i "$RUN/tats@1password.pub" youth true`
Expected: テスト PASS、適用は changed=1、ログインは終了コード 0。

- [ ] **Step 10: 転送したエージェントの RSA 鍵でホスト間と GitHub に入れるか確かめる**

Run: `ssh -A -o IdentitiesOnly=yes -i "$RUN/tats@1password.pub" fox 'ssh-add -l; ssh -o BatchMode=yes hotel true && ssh -T git@github.com 2>&1 | head -1'`
Expected: 4096 の RSA が見え、hotel に入れ、`Hi rewse!`。

- [ ] **Step 11: 両方のリポジトリでコミットする**

```bash
git -C $C commit -am "feat(ssh): offer the 1Password RSA-4096 key first"
git -C $A commit -am "feat(darwin): accept the 1Password RSA-4096 key on the personal Mac"
```

（lint は各リポジトリの pre-commit を先に通す。）

---

### Task 2: hotel の root の鍵を RSA-4096 にする

**Files:**
- Modify: `$A/roles/homeassistant_ha_secondary/vars/main.yml`、`tasks/sshkey.yml`
- Modify: `$A/inventory/host_vars/fox.rewse.jp/ubuntu.yml`
- Test: `$A/tests/test_homeassistant_ha_secondary_ssh.py`

- [ ] **Step 1: 失敗するテストに替える**

`KEY = "/root/.ssh/id_rsa_primary"`。`test_key_is_generated_as_ed25519_on_the_secondary` を `test_key_is_generated_as_rsa_4096_on_the_secondary` にし、`args["type"] == "rsa"`、`args["size"] == 4096` を確かめる。`test_primary_accepts_the_key_only_from_the_secondary` を `test_primary_accepts_only_the_rsa_key` にし、`root@hotel` の行がちょうど 1 つで `from="192.168.0.40",restrict ssh-rsa ` で始まることを確かめる。

Run: `pytest tests/test_homeassistant_ha_secondary_ssh.py -q`
Expected: 3 件 FAIL。

- [ ] **Step 2: 変数とタスクを替える**

`homeassistant_ha_secondary_primary_ssh_key: /root/.ssh/id_rsa_primary`、`sshkey.yml` は `type: rsa`、`size: 4096`。古い鍵ファイルを消すタスクは、新しい鍵で動くのを確かめたあと Step 6 で足す。

Run: `pytest tests/test_homeassistant_ha_secondary_ssh.py -q`
Expected: `test_primary_accepts_only_the_rsa_key` 以外は PASS（inventory は Step 4・6 で直す）。

- [ ] **Step 3: hotel で鍵を作り、スクリプトを替える**

Run: `ansible-playbook home-secondary.yml --tags homeassistant_ha_secondary_sshkey,homeassistant_ha_secondary_rsync,homeassistant_ha_secondary_failover,homeassistant_ha_secondary_sslcert --diff`
Expected: 終了コード 0。スクリプトは `-i /root/.ssh/id_rsa_primary` に変わる。

この時点で fox は新しい鍵を知らないので、次の Step までの間 hotel の同期は失敗する。Step 3 と Step 4 は続けて行う。

- [ ] **Step 4: fox に新しい鍵を足す（古い行は残す）**

`ssh hotel 'sudo cat /root/.ssh/id_rsa_primary.pub'` の 1 行を、`from="192.168.0.40",restrict ` を前に付けて `ubuntu_admin_extra_authorized_keys` の Ed25519 の行の下に足す。

Run: `ansible-playbook home-primary.yml --tags ubuntu_user --diff`
Expected: 1 行増える。

- [ ] **Step 5: hotel の処理が新しい鍵で動くのを確かめる**

Run: 前回の Task 2 Step 11 と同じ確認（`ssh -i /root/.ssh/id_rsa_primary ... "sudo -n rsync --version"`、`homeassistant-sync`・`sslcert-sync` の起動、fox の `journalctl` で `RSA` の受け入れ）。
Expected: `ok`、`inactive` 2 行、`Accepted publickey for tats from 192.168.0.40 ... RSA`。

- [ ] **Step 6: fox から古い行を、hotel から古い鍵ファイルを消す**

inventory から Ed25519 の `root@hotel` 行を消し、`sshkey.yml` の末尾に `sshkey | Remove legacy key`（`/root/.ssh/id_ed25519_primary` と `.pub`、`state: absent`）を足す。

Run: テスト、`ansible-playbook home-primary.yml --tags ubuntu_user --diff`、`ansible-playbook home-secondary.yml --tags homeassistant_ha_secondary_sshkey --diff`、もう一度 Step 5 の確認
Expected: テスト PASS、差分は 1 行減るだけ、古い鍵ファイル 2 つが消える、確認は Step 5 と同じ。

- [ ] **Step 7: lint を通してコミットする**

```bash
git commit -m "feat(homeassistant_ha_secondary): reach the primary with an RSA-4096 key"
```

---

### Task 3: deploy key を RSA-4096 にする

**Files:**
- Modify: `$A/roles/zabbix_money_market/vars/main.yml`、`tasks/app.yml`
- Test: `$A/tests/test_git_checkout_keys.py`

- [ ] **Step 1: 失敗するテストに替える**

`KEY = "/root/.ssh/id_rsa_stock_price_fetcher"`。`test_deploy_key_is_generated_as_ed25519` を `test_deploy_key_is_generated_as_rsa_4096` にし、`type == "rsa"`、`size == 4096` を確かめる。

Run: `pytest tests/test_git_checkout_keys.py -q`
Expected: 1 件 FAIL（変数のパスと type）。

- [ ] **Step 2: 変数とタスクを替え、`app | Remove legacy deploy key`（`state: absent`、古い 2 ファイル）を checkout の後に足す**

- [ ] **Step 3: fox で鍵を作る**

Run: `ansible-playbook home-primary.yml --tags zabbix_money_market_app --diff`
Expected: `Generate deploy key` が changed、`Check out repository` が `Permission denied` で失敗（新しい鍵はまだ GitHub にない）。古い鍵はまだ消えていない（失敗で止まるため）。

- [ ] **Step 4: ユーザーの確認を得て、新しい deploy key を読み取り専用で登録する**

Run: `gh repo deploy-key add "$RUN/stock-price-fetcher.pub" --repo rewse/stock-price-fetcher --title "fox (zabbix_money_market, RSA-4096)"`

- [ ] **Step 5: もう一度流して、checkout が通り古い鍵が消えるのを確かめる**

Run: 同じ playbook、続けて `ssh fox 'sudo ls /root/.ssh/'`
Expected: 終了コード 0、`id_ed25519_stock_price_fetcher*` がない。

- [ ] **Step 6: ユーザーの確認を得て、古い deploy key を GitHub から消す**

Run: `gh repo deploy-key list --repo rewse/stock-price-fetcher` で Ed25519 の ID を確かめ、`gh repo deploy-key delete <id> --repo rewse/stock-price-fetcher`
Expected: 一覧が RSA の 1 本だけになる。

- [ ] **Step 7: lint を通してコミットする**

```bash
git commit -m "feat(zabbix_money_market): check out with an RSA-4096 deploy key"
```

---

### Task 4: Muse の鍵を RSA-4096 にする

**Files:**
- Modify: `$A/roles/muse/vars/main.yml`
- Test: `$A/tests/test_muse.py`
- Modify: `$C/private_dot_ssh/config.tmpl`（htch-runtime の `IdentityFile` 3 か所）
- Test: `$C/tests/test_ssh_config.py`

順番: Muse が鍵を作る → chezmoi を main に入れて Muse が反映する → muse ロールを流す。chezmoi の変更は Task 5 のホスト鍵の設定と一緒に入れる（Task 5 Step 6）。

- [ ] **Step 1: ユーザーに Muse への依頼文を渡す**

貼り付けてそのまま使える形で渡す。内容: `/home/hatch/.ssh/id_rsa` に `ssh-keygen -t rsa -b 4096 -C hatch -N ''` で鍵を作る（既にあれば作らない）、公開鍵を返す、まだ設定は変えない。

- [ ] **Step 2: 失敗するテストを書く**

`tests/test_muse.py` に、`muse_ssh_public_key` が `ssh-rsa ` で始まり `hatch` で終わることを確かめるテストを足す。chezmoi の `tests/test_ssh_config.py` に、htch-runtime の描画で `fox`・`hotel`・`github.com` の `identityfile` が `{"/home/hatch/.ssh/id_rsa"}` になるテストを足す。

Expected: 両方 FAIL。

- [ ] **Step 3: 公開鍵を `muse_ssh_public_key` に入れ、chezmoi の 3 か所を `/home/hatch/.ssh/id_rsa` に替える**

Run: 両方のテスト
Expected: PASS。muse ロールはまだ流さない。

- [ ] **Step 4: Task 5 Step 6 のあと、Muse に chezmoi の反映と確認を頼み、muse ロールを流す**

Run: `ansible-playbook home-primary.yml --tags muse_user --diff` と `home-secondary.yml` の同じ実行（タグ名は `roles/muse/tasks/main.yml` で確かめる）
Expected: `authorized_keys` が RSA の 1 行になる。Muse から `ssh fox true` と `ssh hotel true` が通る（ユーザーに確かめてもらう）。

- [ ] **Step 5: コミットする**

```bash
git -C $A commit -m "feat(muse): accept Muse's RSA-4096 key"
git -C $C commit -m "feat(ssh): use Muse's RSA-4096 key"
```

---

### Task 5: ホスト鍵を RSA に絞る

**Files:**
- Create: `$A/roles/ubuntu/files/host_key_algorithms.conf`
- Modify: `$A/roles/ubuntu/tasks/ssh.yml`
- Test: `$A/tests/test_ubuntu_ssh_host_keys.py`
- Modify: `$C/private_dot_ssh/config.tmpl`
- Test: `$C/tests/test_ssh_config.py`

- [ ] **Step 1: known_hosts に RSA のホスト鍵があるか確かめ、なければ覚えさせる**

確かめる組み合わせ: youth の tats から fox・hotel・alfa・sierra・youth・github.com、fox・hotel・alfa の tats から残りの 2 台と github.com、hotel の root から fox、fox の root から github.com。それぞれ `ssh-keygen -F '[host]:port' -f <known_hosts> | grep ssh-rsa` で見る。ないものは、今の設定のまま `ssh -o UpdateHostKeys=yes <host> true` で 1 回つないで覚えさせる（今のホスト鍵で相手を確かめたうえで、残りのホスト鍵を受け取る）。

Expected: 全組み合わせで `ssh-rsa` の行がある。

- [ ] **Step 2: ユーザーに Muse への依頼文を渡す**

htch-runtime の `/home/hatch/.ssh/known_hosts` について、fox（11022）と hotel（21022）の `ssh-rsa` の行があるか確かめ、なければ `ssh -o UpdateHostKeys=yes` で 1 回つないで覚えさせる。結果を返す。

- [ ] **Step 3: 失敗するテストを書く**

ansible: `host_key_algorithms.conf` の設定行が `["HostKeyAlgorithms rsa-sha2-512,rsa-sha2-256"]` であること、`ssh.yml` にそれを `/etc/ssh/ssh_config.d` に置くタスクがあること。

chezmoi: `test_macs_use_rsa_host_keys`（darwin・`test` で全ホストの `hostkeyalgorithms` が `{"rsa-sha2-512,rsa-sha2-256"}`）、`test_business_mac_prefers_rsa_host_keys`（7cf34ded5d65 で先頭 2 つが `rsa-sha2-512`、`rsa-sha2-256`、`ssh-ed25519` も残る）、`test_muse_uses_rsa_host_keys`（htch-runtime で fox・hotel が `{"rsa-sha2-512,rsa-sha2-256"}`）。

Expected: どれも FAIL。

- [ ] **Step 4: 実装する**

ansible: ファイルとタスク `ssh | Copy client host key config` を足す。chezmoi: darwin の `Host *` に youth 用と corporate Mac 用の値、htch-runtime の分岐の先頭（`UserKnownHostsFile` の隣、どの Host よりも前）に値を置く。それぞれ理由のコメントを 1 つ付ける。

Run: 両方のテスト
Expected: PASS。

- [ ] **Step 5: Linux に当てて確かめる**

Run: `ansible-playbook <3 つ>.yml --tags ubuntu_ssh --diff`、続けて各ホストから残りの 2 台と github.com に `ssh -v -o BatchMode=yes <host> true 2>&1 | grep 'Server host key'`、hotel の root から fox
Expected: 全部 `ssh-rsa`、終了コード 0。hotel の同期が通る。

- [ ] **Step 6: chezmoi を push してプルリクエストを作り、マージして反映する**

ユーザーの確認を得て push、プルリクエストを作り、squash でマージする。youth で `chezmoi update`、各ホストで `ssh -v ... | grep 'Server host key'` が `ssh-rsa`。corporate Mac と htch-runtime の反映はユーザーに頼む（htch-runtime は Task 4 Step 4 へ）。

- [ ] **Step 7: ansible をコミットする**

```bash
git commit -m "feat(ubuntu): prefer RSA host keys in the SSH client"
```

---

### Task 6: Ed25519 の鍵を外す

- [ ] **Step 1: fox・hotel・alfa の ubuntu、sierra の root から `id_ed25519` の行を消し、新しい鍵だけで入れるのを確かめる**

前回の `remove-key.sh` と同じ方法。

- [ ] **Step 2: tats に反映し、youth の `tats@local` を inventory から消して反映する**

`test_only_the_personal_mac_lists_keys` の期待値から `tats@local` を消してから inventory を直す（RED → GREEN）。`ubuntu_user`（3 台）と `darwin_sshd` を流し、youth の `~/.ssh/authorized_keys` に残る `tats@local` の行は手で消す。

- [ ] **Step 3: chezmoi の `agent.toml` から `id_ed25519` を消す**

`test_agent_offers_the_rsa_key_first` を `test_agent_offers_only_the_rsa_key`（`ssh-keys` がちょうど `[{"vault": "chezmoi", "item": "tats@1password"}]`）にして RED を見てから消す。1 コミットなので main に直接入れる（ユーザーの確認を得て push）。

- [ ] **Step 4: ユーザーに GitHub の `tats@local`（Ed25519）を消し、1Password の `id_ed25519` をアーカイブしてもらう**

Run: `ssh -T git@github.com`、`SSH_AUTH_SOCK=... ssh-add -l`
Expected: `Hi rewse!`、RSA 4096 の 1 行だけ。

- [ ] **Step 5: 控えのファイルと `$RUN` を消し、ansible-playbooks を push してプルリクエストを作る**

マージのコミットで spec と plan を `docs/superpowers/archive/` に移す。
