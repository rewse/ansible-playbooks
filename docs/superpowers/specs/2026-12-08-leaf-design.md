# Leaf の導入

## 目的

[Leaf](https://github.com/DeepanshuMishraa/leaf) は、PDF や Markdown、diff、プルリクエストをターミナルで読むツールで、Rex のコマンドパレットから使えるネイティブプラグインを同梱する。Rex を使っている Mac 2台（youth、7cf34ded5d65）と、Ubuntu 3台（fox、alfa、hotel）で使えるようにする。fox と alfa は Rex Server を動かしている。hotel には Rex がまだないので、既存の `rex` ロールを home-secondary に足して Rex Server を動かす。

Leaf は2つの部品からなる。

- プラグイン（Lua）: Rex クライアント側で動く。Rex はリモートホストのセッションでも、パレットのアクションを手元の Mac で実行し、ペインとブロックの操作だけをホストへ送る。
- `leaf` バイナリ: セッションのあるホストで動く。リモートセッションでドキュメントを開くと、プラグインはそのホストに新しいペインを作り、そこで `leaf` を実行する。ホストに `leaf` がなければ `cargo install leaf-reader` でビルドを始め、cargo もなければ止まる。

このため、Mac には `leaf` とプラグインの両方を入れ、Ubuntu には `leaf` だけを入れる。

## ゴール

- youth と 7cf34ded5d65 で、Rex のパレットから Leaf のアクションを使える。
- Mac の Rex と、iPhone と iPad の Rex から hotel に `ssh://` で接続してセッションを開ける。
- fox、alfa、hotel のセッションで Leaf のアクションを使ったとき、ビルドを待たずに `leaf` が起動する。
- `chezmoi apply` が Leaf のブロックを消さず、Leaf が init.lua を書き換えても `chezmoi diff` に差分が出ない。
- playbook の2回目の実行が `changed=0` になる。

## ゴールにしないこと

- Leaf のエージェント連携（`leaf agent setup`、`leaf skills install`、`leaf hook install`）。Claude Code や Kiro の設定を書き換えるので、必要になったら別に扱う。
- Leaf Browser とシミュレーター。これらは Mac 上でしか動かず、追加の設定も要らない。

## 制約

- Leaf は `~/.config/rex/init.lua` を自分で書き換える。`leaf rex install` は `-- >>> leaf >>>` から `-- <<< leaf <<<` までのブロックを末尾に足し、`~/.config/rex/plugins/leaf/init.lua` にプラグイン本体を書く。その後も起動のたびに、ブロック内の `-- plugin:` 行（プラグインのソースのハッシュ）を更新する。ドキュメントを開いたり閉じたりするたびに `-- open:` 行も書き換える。Rex は init.lua が変わったときしかパレットのアクションを取り直さないので、文書を開いている間だけ出すアクションをこの書き換えで切り替えている。
- init.lua は `~/git/chezmoi` の `dot_config/rex/init.lua` が普通のファイルとして管理している。このままでは `chezmoi apply` がブロックを消す。
- ブロックの `dofile(...).setup({ bin = { ... } })` には、`leaf rex install` を実行したバイナリのパス（`std::env::current_exe()`）が入る。`/opt/homebrew/bin/leaf` で実行すれば Homebrew のシンボリックリンクのパスが入り、`brew upgrade` 後もパスが変わらない。Cellar の版付きパスで実行すると、古い版が消えたときに壊れる。
- `leaf rex install` は `rex config check` と `rex config reload` を呼ぶ。`rex` は `LEAF_REX`、`REX_BIN_DIR`、`PATH` の順で探す。
- Linux の prebuilt バイナリは glibc 2.35 以上と ALSA（`libasound2t64`）を必要とする。fox は Ubuntu 24.04（aarch64、glibc 2.39）、alfa は Ubuntu 24.04（x86_64）、hotel は Ubuntu 24.04（aarch64、glibc 2.39）で条件を満たす。
- Leaf は頻繁にリリースされる（v0.19.3 から v0.20.5 までの8日間で8回）。

## 方式の検討

init.lua の扱い:

- chezmoi の `modify_` スクリプトにする（採用）。chezmoi が持つ部分は今の内容をそのまま書き出し、実ファイルにある Leaf のブロックだけを引き継ぐ。Zed の `dot_config/zed/modify_private_settings.json.tmpl` が `ssh_connections` を引き継ぐのと同じやり方。
- init.lua に `dofile` を chezmoi 側で直書きする。Leaf のブロックがないと `-- open:` 行と `-- plugin:` 行の更新が効かず、文書を開いたときのアクションが出ない。`leaf` を更新してもプラグイン本体が古いまま残る。
- chezmoi は今のままにして、ansible で `leaf rex install` を毎回実行する。`chezmoi apply` と ansible が交互にファイルを書き換え続ける。

Mac への入れ方（利用者が B を選んだ）:

- A. Mac も GitHub リリースを `aged_release` で入れる。クールダウンがかかり、Mac と Linux のバージョンがそろう。
- B. Mac は Homebrew tap `deepanshumishraa/tap/leaf`、Linux は `aged_release`（採用）。Leaf の README が案内する方法の一つで、mo や mcporter と同じく tap から入れ、darwin ロールの `upgrade.yml` の `brew upgrade` で更新される。Mac は常に最新、Linux は4日以上前のリリースになる。

## 設計

### ansible-playbooks: `roles/leaf`

Mac と Linux の両方で使うので、独立したロール `leaf` にする。restic と同じく、`tasks/main.yml` で `ansible_facts['system']` を条件に `darwin.yml` と `linux.yml` を import する。

`tasks/darwin.yml`（タグ `leaf_darwin`）:

1. `community.general.homebrew_tap` で `deepanshumishraa/tap` を追加する。
2. `brew trust --formula deepanshumishraa/tap/leaf` で信頼する。darwin ロールの `tap.yml` と同じく `changed_when: false` にする。
3. `community.general.homebrew` で `deepanshumishraa/tap/leaf` を入れる（`state: present`）。更新は darwin ロールの `brew upgrade` に任せる。
4. init.lua に `-- >>> leaf >>>` があるかを調べ、なければ `/opt/homebrew/bin/leaf rex install` を実行する。`rex` が見つかるよう `LEAF_REX` か `PATH` を渡す。ブロックがあれば実行しない。ブロックができた後のプラグインの更新は、Leaf 自身が起動時に行う。

`tasks/linux.yml`（タグ `leaf_linux` と `update`）:

1. `libasound2t64` を apt で入れる。
2. `aged_release` で `github-release:DeepanshuMishraa/leaf` の `leaf-<arch>-unknown-linux-gnu.tar.gz` を解決する。`<arch>` は `ansible_facts['architecture']`（`x86_64` か `aarch64`）で、アセット名とそのまま一致する。
3. `get_url` で、版を含む名前で `/usr/local/src/` に置く。checksum には lookup が返す sha256 を使う。
4. `unarchive` で `leaf` だけを `/usr/local/bin` に展開する（root 所有、`0755`）。check mode ではアーカイブがないので展開を飛ばす。
5. `/usr/local/src` の古いアーカイブを消す。

ubuntu ロールの `hugo.yml` と restic の `linux.yml` を手本にする。`leaf` は `/usr/local/bin` にあれば、プラグインがリモートで実行する `command -v leaf` で見つかる。

playbook: darwin-personal、darwin-business、home-primary、home-secondary、cloud-workstation に `leaf` ロールを足す。並びは層ごと、層の中ではアルファベット順の規約に従う。

### ansible-playbooks: hotel の Rex

home-secondary.yml に既存の `rex` ロールを足す。ロールは fox と alfa で使っているものをそのまま使い、中身は変えない。apt リポジトリ（preview チャンネル）、Ubuntu の Perl 版 rex を -1 にする pin、`rex` パッケージ、admin の linger と user unit の `rex.socket` がそろう。Mac からは fox と同じく SSH（`ssh://tats@hotel.rewse.jp:21022`）で接続する。

iPhone と iPad の Rex も SSH で接続する。fox の `inventory/host_vars/fox.rewse.jp/ubuntu.yml` にある iOS の鍵2本（iPhone の `rex@atom`、iPad の `rex@chemical`）を、新しく作る `inventory/host_vars/hotel.rewse.jp/ubuntu.yml` の `ubuntu_admin_extra_authorized_keys` に同じコメント付きで書く。fox のファイルにある `root@hotel` の鍵は fox のためのものなので、hotel には書かない。ubuntu ロールの `user` コンポーネントが、ubuntu ユーザーの鍵の後にこのリストを足して tats の `authorized_keys` を書き直すので、`--tags ubuntu_user` で反映する。この鍵は tats の NOPASSWD sudo も使える点は fox と同じ。hotel の SSH は UDM のポート転送（WAN 21022）で外からも届く。`tests/test_rex.py` の playbook のテストが home-primary だけを見ているなら、home-secondary も確かめるように広げる。

テスト: `tests/test_leaf.py` に、既存の `tests/test_rex.py` と同じ形の契約テストを置く。アセット名の形、Linux 側の checksum 指定、`leaf rex install` を `/opt/homebrew/bin/leaf` で実行すること、5つの playbook がロールを含むことを確かめる。

### chezmoi: `dot_config/rex/modify_init.lua.tmpl`

`dot_config/rex/init.lua` の中身を `.chezmoitemplates/rex-init.lua` に移す。init.lua は modify スクリプトで描画する。スクリプトは Zed と同じく Python で書き、base を `include ... | b64enc` で埋め込む。

動作:

- 標準入力で受けた実ファイルから、`-- >>> leaf >>>` の行から次の `-- <<< leaf <<<` の行までを取り出す。開始と終了の両方がそろったときだけブロックとみなす。Leaf の `with_block` と同じ条件にする。
- ブロックがなければ base をそのまま出力する。
- ブロックがあれば、Leaf が追記するときと同じ形で出力する。末尾の改行を除いた base、空行、ブロック（末尾は改行）の順に並べる。こうすると Leaf が書いたファイルと chezmoi の出力が1バイトも違わず、`chezmoi diff` に差分が出ない。

テスト: `tests/test_rex_init.py` を `tests/test_zed_settings.py` と同じ形で置き、ブロックなし、ブロックあり（`-- open:` 行を含む）、終了行のない壊れたブロック、空の入力（ファイルが未作成）の4つを確かめる。

### 適用順

1. chezmoi の変更を先に main に入れ、両 Mac で `chezmoi apply` する。init.lua の中身は変わらない。
2. ansible の変更を入れ、Mac、fox、alfa は `--tags leaf`、hotel は `--tags ubuntu_user,rex,leaf` で適用する。
3. Mac で `chezmoi diff` が空のままであることを確かめる。

### 確認

- Mac: `leaf --version`。init.lua にブロックがあり、`dofile` の bin が `/opt/homebrew/bin/leaf` であること。Rex のパレットに Leaf のアクションが出ること。Leaf でドキュメントを開いて閉じた後も `chezmoi diff` が空であること。
- fox と alfa: `leaf --version`。Mac から fox のセッションで「Leaf: Open Document…」を開き、ビルドせずに起動すること。
- hotel: `rex version` と `rex server status` がそろい、`apt-cache policy rex` で Ubuntu の Perl 版 rex が -1 になっていること。Mac から `rex -S ssh://tats@hotel.rewse.jp:21022 ls` が通ること。ビルドせずに起動すること。iPhone と iPad の Rex に `ssh://tats@hotel.rewse.jp:21022` を Remote Host として足し、セッションを開けること（利用者が端末で確かめる）。
- 両 playbook の2回目が `changed=0` であること。

## 実装者に任せること

- `leaf rex install` を実行するかの判定方法（`slurp` で読むか、`stat` と組み合わせるか）。init.lua がまだないときも動くこと。
- `rex` の渡し方（`LEAF_REX=/opt/homebrew/bin/rex` か `PATH` か）。
- 契約テストの細かな項目。
