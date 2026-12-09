# DriveLens 導入 実装計画

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 上流 DriveLens を自前ビルドし、fox の `https://drivelens.rewse.jp` から外出先のスマホで使えるようにする。

**Architecture:** 新ロール `drivelens` が `aged_release` の `github-tag:` で上流のタグを cooldown 付きで解決して `/usr/local/src/drivelens` にチェックアウトし、API は上流の Dockerfile で、Web アプリは Node コンテナの中で fox 上でビルドする。API はコンテナで、Web アプリは Apache が同じオリジンで配る。入口は CloudFront + WAF、守りは DriveLens の端末トークン、fail2ban、CSP。

**Tech Stack:** Ansible（community.docker の docker_image_build と docker_compose_v2）、Docker Buildx、Docker Compose、Apache 2.4、fail2ban、PostgreSQL（Aurora）、pytest + jinja2。

> **改訂（2026-12-09）:** ビルドを GitHub Actions（`rewse/drivelens-build`）から fox に移した。Task 2、Task 4、Task 9 は廃止し、Task 3 の container 部分は Task 10 で置き換える。新しい作業は Task 10〜13。実行順は 1, 3, 5, 6（済み）→ 10, 11, 12 → 7 → 8 → 13。

**Spec:** `docs/superpowers/archive/specs/2026-12-08-drivelens-design.md`

## Global Constraints

- ホスト名は `drivelens.rewse.jp`、ロール名とCompose プロジェクト名は `drivelens`、データは `/srv/drivelens`、Compose は `/etc/compose/drivelens/compose.yaml`。
- 上流は `aged_release` の `github-tag:zzflsxygod/drivelens`（`branch='main'`、`days` は指定しない）で解決し、`/usr/local/src/drivelens` にそのコミットをチェックアウトする。API と Web アプリは同じタグから作る。
- API のイメージはローカルの `drivelens-api:<上流タグ>`。Web アプリは `/srv/drivelens/web/<上流タグ>/` に書き出し、`/srv/drivelens/web/current` をそこへのリンクにする。
- Web アプリのビルドに使う Node イメージは `aged_release` の `oci:docker.io/library/node`（`pattern='^24\.\d+\.\d+-bookworm-slim$'`、`platform='linux/arm64'`）。上流のコードと npm のスクリプトはビルドコンテナの中だけで動く。
- 環境変数: `DATABASE_URL`（ユーザー `drivelens`、`sslmode=verify-full`、`sslrootcert` は RDS の CA バンドル）、`API_TOKEN`、`DRIVELENS_CORS_ORIGINS=https://drivelens.rewse.jp`、`DRIVELENS_OWNER_KEY_MODE=pair-only`、`DRIVELENS_TRUST_PROXY_HEADERS=true`、`DRIVELENS_VAPID_SUBJECT=mailto:{{ admin_email }}`、`RUST_LOG=info`。
- CSP: `default-src 'self'; connect-src 'self' https://tiles.openfreemap.org https://tile.openstreetmap.org; img-src 'self' data: blob: https://tiles.openfreemap.org https://tile.openstreetmap.org; style-src 'self' 'unsafe-inline'; script-src 'self'; font-src 'self' data:; worker-src 'self' blob:; child-src 'self' blob:; manifest-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'none'`。
- DB ロール `drivelens` が SELECT できるのは `addresses`、`cars`、`charges`、`charging_processes`、`drives`、`geofences`、`positions`、`states`、`updates` だけ。
- 1Password 項目: `PostgreSQL - drivelens`（username、password）、`DriveLens`（API トークン）。どちらもユーザーに作ってもらい、項目 ID を受け取る。
- 外部への書き込み（リポジトリ作成、push、PR、デプロイ、DNS、UniFi、本番 apply）は、その直前にユーザーに言葉で確認する。

## Review Focus

- 上流が `v1.8.0-rc1` のようなプレリリースや、`main` に含まれないコミットにタグを打つ、または cooldown 中にタグを付け替える: 選ばれない（`aged_release` の既存テストが担保し、Task 10 は `github-tag:` と `branch='main'` を使うことをテストする）。
- クライアントが `CF-Connecting-IP`、`X-Real-IP`、`X-Forwarded-For` を偽装する: API と fail2ban は CloudFront が見た送信元で数える（Task 5 のヘッダーテスト、Task 6 のフィルターテスト）。
- `/api/` 以外の存在しないパス（`/drives/123` などの SPA ルート）を直接開く: `index.html` が返る。`/api/` の存在しないパスは API の 404 のまま（Task 5）。
- 新しいタグへの切り替え: 2回目の実行が `changed=0`（イメージと Web アプリのビルドは、そのタグの成果物がすでにあれば走らない）、古い版のディレクトリとイメージは残らず、切り替え中も Apache の DocumentRoot が空にならない（Task 10、Task 11、Task 8 の2回目の実行）。
- `Origin: https://drivelens-app.oharuru.com` からの preflight: `Access-Control-Allow-Origin` が返らない（Task 8 の確認）。

---

### Task 1: AGENTS.md の更新

**Files:**
- Modify: `AGENTS.md`（Update Policy、Subdomains）

- [ ] **Step 1:** Update Policy の「Track the default branch of repositories and images owned by this account without a cooldown」の直後に、次の趣旨の一文を英語で足す: このアカウントのリポジトリやイメージでも、第三者のソースを変更せずに再ビルドするだけのもの（例: `rewse/drivelens-build`）は第三者のものとして扱い、cooldown をかける。
- [ ] **Step 2:** Subdomains の `~/git/security-agent` を `~/git/security-findings` に直す。
- [ ] **Step 3:** `uvx --with pre-commit-uv==4.3.0 pre-commit@4.6.2 run --all-files --show-diff-on-failure` が通ることを確かめる。
- [ ] **Step 4:** コミット: `docs(agents): treat unmodified rebuilds of third-party source as third-party`

### Task 2: ビルド用リポジトリ `rewse/drivelens-build`（廃止、実行しない）

> 廃止: ビルドを fox に移したので実行しない。作ったリポジトリと Pullfrog 設定は Task 13 で片付ける。

**Files（`~/git/drivelens-build` に新規作成）:**
- Create: `README.md`、`.github/workflows/build.yml`、`.github/workflows/{gitleaks,lint,pullfrog,trufflehog}.yml`、`.github/dependabot.yml`、`.pre-commit-config.yaml`、`scripts/select-tag.sh`、`tests/select-tag.bats` もしくは `tests/test_select_tag.sh`（形式は実装者が選ぶ）

**Interfaces:**
- Produces: `ghcr.io/rewse/drivelens-api:<tag>`（linux/arm64、公開パッケージ）、リリース `<tag>` とアセット `drivelens-web-<tag>.tar.gz`（`dist-web/` の中身をアーカイブ直下に置く）、リリースノートの1行 `upstream-commit: <40桁SHA>`。

- [ ] **Step 1:** github-config スキルの「New repository setup」の 1〜8 と、「Every workflow」「Specific workflows」「pre-commit」「Rulesets」を読み、既存の公開 `rewse/*` リポジトリ（例: `~/git/gnucash-quick-expense`）から `gitleaks.yml`、`lint.yml`、`pullfrog.yml`、`trufflehog.yml`、`dependabot.yml`（`github-actions` と `pre-commit` のみ）、`.pre-commit-config.yaml`（actionlint、check-jsonschema、shellcheck、zizmor）を写す。
- [ ] **Step 2:** `scripts/select-tag.sh` のテストを書く。入力は上流リリース一覧の JSON（`gh api repos/zzflsxygod/drivelens/releases` の形）と、各タグのコミットが `main` の祖先かどうかの判定結果、ビルド済みタグ一覧。期待: プレリリースとドラフトを除き、`main` の祖先で、`^v\d+(\.\d+)+$` に合う最新の1つを出力する。それがビルド済みなら何も出力しない。
- [ ] **Step 3:** テストが失敗することを確かめる。
- [ ] **Step 4:** `scripts/select-tag.sh` を実装する。最新の1つだけをビルドし、古いタグは遡らない（実装者の判断として README にも書く）。
- [ ] **Step 5:** テストが通ることを確かめる。
- [ ] **Step 6:** `build.yml` を書く。`schedule`（github-config に従い他と重ならない分）と `workflow_dispatch`。ジョブ: `select`（`ubuntu-latest`、上流を `git clone --filter=blob:none` して祖先判定、`select-tag.sh` を実行）→ `api`（`ubuntu-24.04-arm`、上流をそのタグで checkout、`docker/build-push-action` で `api/Dockerfile` を `linux/arm64` だけビルドして push、`packages: write`）→ `web`（`app/` で Node 24 を使い `npm ci` と `npm run build:web`、tarball 作成）→ `release`（`gh release create <tag>`、ノートに `upstream-commit:`、アセット添付、`contents: write`）。`api` と `web` は `select` が空なら動かない。
- [ ] **Step 7:** pre-commit とテストがローカルで通ることを確かめる。
- [ ] **Step 8:** README に、上流へのリンク、上流のタグをそのまま再ビルドすること、AGPL-3.0-or-later でソースは上流にあること、最新の1つだけをビルドすることを書く。コミットし、ユーザーに README の内容とリポジトリ作成・push の可否を言葉で確認してから、`gh repo create rewse/drivelens-build --public` と push を行う。github-config の設定（squash のみ、Dependabot、Pullfrog、`Protect main`、Pullfrog の configure）を済ませる。`AWS_BEARER_TOKEN_BEDROCK` の登録が止められたら、コマンドをユーザーに渡す。
- [ ] **Step 9:** `gh workflow run build.yml` で手動実行し、成功を確かめる。`gh api /users/rewse/packages/container/drivelens-api/versions` にタグ `v1.7.0` が、`gh release view v1.7.0 -R rewse/drivelens-build --json assets` にアセットと `digest` が出ることを確かめる。パッケージの公開範囲を public にする。

### Task 3: `drivelens` ロールの骨組み、config、container

**Files:**
- Create: `roles/drivelens/{meta/main.yml,vars/main.yml,handlers/main.yml}`、`roles/drivelens/tasks/{main.yml,config.yml,container.yml}`、`roles/drivelens/templates/{drivelens.env.j2,compose.yaml.j2}`
- Create: `tests/test_drivelens.py`
- Modify: `home-primary.yml`（`docker` と `enecoq_data_fetcher` の間に `drivelens`）

**Interfaces:**
- Produces: 変数 `drivelens_data_dir: /srv/drivelens`、`drivelens_hostname: drivelens.rewse.jp`、`drivelens_port`（loopback、既存と重ならない値を実装者が選ぶ）、`drivelens_database_host`（= TeslaMate の `teslamate_database_tls_host` と同じ値を書く）、`drivelens_database_name`、`drivelens_database_username`、`drivelens_database_password`、`drivelens_api_token`、`drivelens_database_ca_url`、`drivelens_database_ca_checksum`。fact `__drivelens_image`（`.ref` が `tag@digest`、`.version` がタグ）。ハンドラー `Restart drivelens`（env 変更で再作成）、`Reload Apache`、`Restart fail2ban`。
- Consumes: Task 2 のイメージ。

- [ ] **Step 1:** `tests/test_drivelens.py` にテストを書く（`tests/test_filebrowser.py` と同じく jinja2 で描画）。
  - `test_env_sets_the_spec_values`: `drivelens.env.j2` を描画した結果に、Global Constraints の7変数が全部あり、`DRIVELENS_CORS_ORIGINS=https://drivelens.rewse.jp`、`DRIVELENS_OWNER_KEY_MODE=pair-only`、`DRIVELENS_TRUST_PROXY_HEADERS=true`。
  - `test_database_url_verifies_the_server`: `DATABASE_URL` が `postgres://drivelens:` で始まり、`sslmode=verify-full` と `sslrootcert=` を含み、パスワードの `@`、`/`、`%` が URL エンコードされている（パスワード `p@ss/w%rd` で確かめる）。
  - `test_compose_hardens_the_container`: `compose.yaml.j2` の `name` が `drivelens`、ポートが `127.0.0.1:` で始まる、`read_only: true`、`security_opt` に `no-new-privileges:true`、`cap_drop: [all]`、CA バンドルが読み取り専用でマウントされる。
  - `test_container_lookup_is_temporarily_uncooled`: `container.yml` の `aged_release` が `oci:ghcr.io/rewse/drivelens-api` と `days=0` を含む（Task 9 で反転させる）。
  - `test_main_imports_components_with_tags`: `main.yml` が `config`、`container`、`web`、`apache`、`fail2ban` をこの順で import し、`container` と `web` だけに `update` タグがある。
- [ ] **Step 2:** テストが失敗することを確かめる: `uv run --with pytest --with ansible-core --with jinja2 pytest tests/test_drivelens.py -v`
- [ ] **Step 3:** ロールを実装する。`roles/filebrowser` と `roles/teslamate`（CA バンドルの `get_url`、check mode での親ディレクトリの扱い、`Restart` ハンドラーの `recreate: always`）に倣う。meta の依存は `fail2ban`、`docker`、`httpd`。Secret Reference は Task 7 で入れるので、ここでは `op://ansible/<drivelens-db-item>/password` のような仮の参照を置き、Task 7 で置き換える。
- [ ] **Step 4:** テストが通ることを確かめる。
- [ ] **Step 5:** コミット: `feat(drivelens): add API container`

### Task 4: `web` コンポーネント（廃止、実行しない）

> 廃止: リリースアセットの取得をやめ、Task 11 の fox 上のビルドに置き換える。

**Files:**
- Create: `roles/drivelens/tasks/web.yml`
- Modify: `tests/test_drivelens.py`

**Interfaces:**
- Produces: `/srv/drivelens/web/<tag>/`（展開先）と `/srv/drivelens/web/current`（`<tag>` へのシンボリックリンク）。Apache の DocumentRoot は `/srv/drivelens/web/current`。
- Consumes: Task 2 のアセット、Task 3 の `drivelens_data_dir`。

- [ ] **Step 1:** テストを書く。
  - `test_web_lookup_pins_the_asset`: `aged_release` が `github-release:rewse/drivelens-build`、`asset='drivelens-web-{version}.tar.gz'`、`days=0` を含み、ダウンロードタスクが `checksum` に解決結果の sha256 を渡す。
  - `test_web_switches_by_symlink`: `current` のリンクを張るタスクが `ansible.builtin.file` の `state: link` で、展開タスクより後にあり、展開タスクは `creates` か展開先の存在確認で2回目を changed にしない。
  - `test_web_removes_other_versions`: リンク後に、`current` と今の `<tag>` 以外を消すタスクがある。
- [ ] **Step 2:** テストが失敗することを確かめる。
- [ ] **Step 3:** `web.yml` を実装する。check mode でダウンロード先が無いときは展開とリンクを飛ばし、`debug`（`verbosity: 0`）で理由を出す。
- [ ] **Step 4:** テストが通ることを確かめる。
- [ ] **Step 5:** コミット: `feat(drivelens): serve the web app`

### Task 5: `apache` コンポーネント

**Files:**
- Create: `roles/drivelens/tasks/apache.yml`、`roles/drivelens/templates/drivelens.rewse.jp.conf.j2`
- Modify: `tests/test_drivelens.py`

**Interfaces:**
- Consumes: Task 3 の `drivelens_hostname`、`drivelens_port`、Task 4 の DocumentRoot。
- Produces: `other_vhosts_access.log` の `drivelens.rewse.jp:443 <client> ...` 行（Task 6 のフィルターが読む）。

- [ ] **Step 1:** テストを書く（`tests/test_internet_exposure.py` の `FileBrowserForwardedForTest` と `FileBrowserBrowserPolicyTest` の書き方に倣う）。
  - `test_vhost_drops_client_address_headers`: `RequestHeader unset X-Forwarded-For`、`X-Real-IP`、`CF-Connecting-IP`、`X-Forwarded-Host` がどれも `early` なしである。
  - `test_policy_matches_the_spec`: `Header always set Content-Security-Policy` の値を分解した辞書が Global Constraints の CSP と一致する。
  - `test_security_headers`: `Strict-Transport-Security "max-age=31536000"`、`X-Content-Type-Options "nosniff"`、`Referrer-Policy "no-referrer"`、`Permissions-Policy "camera=(), microphone=(), geolocation=(), payment=()"`、`X-Frame-Options "DENY"`。
  - `test_only_api_and_health_reach_the_api`: `ProxyPass` は `/api/` と `/health` の2つだけで、どちらも `http://127.0.0.1:<port>` 宛て。
  - `test_spa_fallback_spares_the_api`: `/api/` と `/health` を除いて、存在しないファイルを `/index.html` に回す設定がある（`FallbackResource /index.html` を使い、`/api/` の `<Location>` で `FallbackResource disabled` にするなど。方式は実装者が選び、テストはその方式に合わせる）。
  - `test_cache_control_follows_upstream`: `/assets/` が `public, max-age=31536000, immutable`、`index.html`、`sw.js`、`manifest.webmanifest` が `no-cache`、`manifest.webmanifest` の Content-Type が `application/manifest+json`。
  - ローカルに Apache があるときだけ動く実機テスト（`tests/test_teslamate_vhost.py` の起動方法に倣い、無ければ skip）: 偽 `CF-Connecting-IP` 付きのリクエストで、背後のテスト用サーバーが受け取るヘッダーにその値が無い。
- [ ] **Step 2:** テストが失敗することを確かめる。
- [ ] **Step 3:** vhost と `apache.yml` を実装する（`a2ensite`、`Reload Apache`。必要なモジュール `headers`、`proxy`、`proxy_http`、`rewrite` の有効化は httpd ロールが済ませているか確かめ、足りなければ足す）。Sec-Fetch-Site による他サイトからの書き込み拒否を FileBrowser と同じく `/api/` に付ける。
- [ ] **Step 4:** テストと、`tests/test_cloudfront_origin.py`、`tests/test_internet_exposure.py` の既存テストが通ることを確かめる。
- [ ] **Step 5:** コミット: `feat(drivelens): add the drivelens.rewse.jp vhost`

### Task 6: `fail2ban` コンポーネント

**Files:**
- Create: `roles/drivelens/tasks/fail2ban.yml`、`roles/drivelens/templates/{fail2ban-filter.conf.j2,fail2ban-jail.conf.j2}`
- Modify: `tests/test_fail2ban_apache.py`（`JailActionTest` の一覧に `drivelens`）、`tests/test_fail2ban_filters.py`

- [ ] **Step 1:** `tests/test_fail2ban_filters.py` にテストを書く（既存の `access_line` を使う）。
  - `drivelens.rewse.jp` の `GET /api/summary` 401 と `POST /api/auth/pair` 403 を数える。
  - `drivelens.rewse.jp` の `/api/` 200、`/assets/x.js` 404、別 vhost（`nas.rewse.jp`）の `/api/` 401 は数えない。
  - 数えたアドレスは行の2番目のフィールド（Apache が `%a` で記録した値）である。
- [ ] **Step 2:** `JailActionTest` の一覧に `drivelens` を足し、両方のテストが失敗することを確かめる。
- [ ] **Step 3:** filter と jail を `roles/filebrowser` に倣って実装する（`backend = auto`、`port = http,https`、`action = %(action_)s apache-deny`、`logpath = /var/log/apache2/other_vhosts_access.log`）。
- [ ] **Step 4:** テストが通ることを確かめる。全体の `uv run --with pytest --with ansible-core pytest tests` と pre-commit も通す。
- [ ] **Step 5:** コミット: `feat(drivelens): ban repeated token failures`

### Task 7: 秘密情報と DB ロール

**Files:**
- Modify: `roles/drivelens/vars/main.yml`

- [ ] **Step 1:** ユーザーに、1Password の `ansible` vault に `PostgreSQL - drivelens`（username `drivelens`、password は `openssl rand -hex 24` 相当）と `DriveLens`（フィールド `credential` に `openssl rand -hex 24` 相当の値）を作ってもらい、項目 ID を受け取る。
- [ ] **Step 2:** 項目のフィールドを値を出さずに確かめる（`direnv exec . op item get <id> --vault ansible --format json | jq -r '.fields[] | "\(.id)\t\(.label)\t\(.type)"'`、`op read ... | wc -c` が 1 より大きい）。
- [ ] **Step 3:** `vars/main.yml` の仮の参照を項目 ID の Secret Reference に置き換え、DB 名は TeslaMate と同じ項目（`f6jqsrpzvfqjxge4ntvalkwbte` の `database`）を参照する。テストと pre-commit を通してコミット: `feat(drivelens): reference the credentials`
- [ ] **Step 4:** DB 初期化 SQL を `/tmp/drivelens.*/setup.sql` に用意する。上流の `deploy/setup.sql` を元に、ロール名を `drivelens`、`GRANT SELECT ON ALL TABLES` と `ALTER DEFAULT PRIVILEGES` を9テーブルの `GRANT SELECT` に置き換える。
- [ ] **Step 5:** ユーザーに確認してから、fox で TeslaMate の所有者ロールとして `psql -v ro_pass=...` で流す（パスワードは標準入力か環境変数で渡し、argv に載せない）。止められたらコマンドをユーザーに渡す。
- [ ] **Step 6:** `drivelens` で接続し、`SELECT count(*) FROM drives` が成功し、`SELECT 1 FROM private.tokens` と `INSERT INTO drives ...` が権限エラーになることを確かめる。

### Task 8: fox への導入と公開

- [ ] **Step 1:** `git fetch` 後、`OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES direnv exec . ansible-playbook home-primary.yml --tags drivelens --check --diff` が失敗なく終わることを確かめる。初回はチェックアウトが無いのでビルドは飛ばされ、その旨の debug が出る。
- [ ] **Step 2:** ユーザーに確認してから `--tags drivelens` で適用する。止められたらコマンドをユーザーに渡す。ビルドにかかった時間を記録し、2回目が `changed=0` になることを確かめる。導入される版（2026-12-09 時点で v1.5.0）の API ログに、DB の権限エラーが無いことを確かめる。
- [ ] **Step 3:** fox 上で `curl -s https://drivelens.rewse.jp/health --resolve drivelens.rewse.jp:443:127.0.0.1` が答え、トークンなしの `/api/summary` が 401、`fail2ban-client status drivelens` が jail を示すことを確かめる。
- [ ] **Step 4:** UniFi に `drivelens.rewse.jp` → `fox.rewse.jp` の CNAME ポリシー（`ttlSeconds: 0`）を足す。手順はメモリ `rewse-jp-hostname-routing` と AGENTS.md の UniFi の節に従う。`dig @192.168.0.1 drivelens.rewse.jp` で確かめる。
- [ ] **Step 5:** `~/git/cloudfront-waf` で `drivelens` を名前の一覧すべて（`Aliases`、`SUBDOMAINS`、2つのテスト、README と docs/setup.md の一覧と数）に足す。例はコミット `72b9c81`。テストを通し、ブランチと PR で進め、ユーザーに確認してから `AWS_PROFILE=cloudfront-waf-deploy scripts/deploy.sh` と `scripts/switch-dns.sh cloudfront` を実行する。
- [ ] **Step 6:** `~/git/security-findings` に `drivelens.rewse.jp` の pentest を足す（メモリ `rewse-jp-hostname-routing` の pentest の項目に列挙された全箇所）。ブランチと PR で進め、ユーザーに確認してからデプロイし、ドメインを検証し、`continuum-github setup pr-review` を再実行する。
- [ ] **Step 7:** CloudFront 経由で確かめる: `curl --resolve drivelens.rewse.jp:443:<edge IP>` で `/health` が答え、偽 `CF-Connecting-IP` を付けた失敗が Apache ログと fail2ban で実アドレスとして数えられ、`Origin: https://drivelens-app.oharuru.com` の preflight に `Access-Control-Allow-Origin` が返らない。
- [ ] **Step 8:** ユーザーにスマホの 5G で確かめてもらう: `https://drivelens.rewse.jp` を開き、サーバーアドレス `https://drivelens.rewse.jp` と `DriveLens` 項目のトークンで端末を登録し、ホーム、走行、充電、地図が表示される。通知を有効にし、走行後に Push が届く。開発者ツール（Mac の Safari でスマホを検査、または Mac のブラウザ）で、fox と地図タイル以外への通信と CSP 違反が無いことを確かめる。
- [ ] **Step 9:** Task 13 へ進む。

### Task 9: 段階 2（cooldown への切り替え）（廃止、実行しない）

> 廃止: 最初から cooldown を守り、上流の取り下げも `github-tag:` の解決で扱うので不要。spec と plan のアーカイブと main への取り込みは Task 13 で行う。

ビルド用リポジトリで v1.7.0 を公開してから `supply_chain_cooldown_days`（4日）が過ぎた後に行う。それより前に切り替えると、`aged_release` が何も返さず apply が失敗する。

**Files:**
- Modify: `roles/drivelens/tasks/container.yml`、`roles/drivelens/tasks/web.yml`、`tests/test_drivelens.py`
- Modify（`~/git/drivelens-build`）: `.github/workflows/build.yml`、`scripts/` に取り下げ確認のスクリプトとテスト

- [ ] **Step 1:** `test_container_lookup_is_temporarily_uncooled` を `test_container_lookup_applies_the_cooldown`（`days=` を含まない）に、`test_web_lookup_pins_the_asset` の `days=0` の期待も反転させ、失敗を確かめる。
- [ ] **Step 2:** `days=0` と一時的な例外のコメントを消し、テストが通ることを確かめる。
- [ ] **Step 3:** drivelens-build に、ビルド済みのリリースごとに、上流のタグがまだあり、リリースノートの `upstream-commit:` を指しているかを確かめるスクリプトとテストを書く。違えば、そのリリースと ghcr のパッケージバージョンを削除する（`packages: write`、`contents: write`）。`build.yml` の毎回の実行で `select` より前に走らせる。
- [ ] **Step 4:** drivelens-build の変更を PR で入れ、手動実行で取り下げ確認が何も消さずに終わることを確かめる。
- [ ] **Step 5:** `--tags drivelens --check --diff` と適用で、同じ `tag@digest` に解決され `changed=0` になることを確かめる。
- [ ] **Step 6:** spec と plan を `docs/superpowers/archive/` へ移し、このコミットで ansible-playbooks の変更を main に入れる（PR、squash、タイトルは `feat(drivelens): self-host DriveLens`）。

### Task 10: ソースの取得と API イメージのビルド

**Files:**
- Create: `roles/drivelens/tasks/source.yml`
- Modify: `roles/drivelens/tasks/container.yml`（全面）、`roles/drivelens/templates/compose.yaml.j2`（`image`）、`roles/drivelens/vars/main.yml`（`drivelens_src_dir` を足す）
- Modify: `tests/test_drivelens.py`

**Interfaces:**
- Produces: `source.yml`（`container.yml` と `web.yml` が先頭で `ansible.builtin.import_tasks: source.yml` する）。fact `__drivelens_source`（`.version` がタグ、`.commit` がコミット SHA）。register `__drivelens_git`（`ansible.builtin.git` の結果）。変数 `drivelens_src_dir: /usr/local/src/drivelens`。ローカルイメージ `drivelens-api:{{ __drivelens_source.version }}`。
- Consumes: Task 3 の `drivelens_data_dir`。

- [ ] **Step 1: テストを書き換える。** `test_container_lookup_is_temporarily_uncooled` と `test_container_follows_the_release_version` を消し、次を足す。

```python
class SourceTest(unittest.TestCase):
    def test_source_resolves_the_upstream_tag_with_the_cooldown(self):
        text = task_text("source.yml")
        self.assertIn("'github-tag:zzflsxygod/drivelens'", text)
        self.assertIn("branch='main'", text)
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
            t for t in tasks("container.yml") if "community.docker.docker_image_build" in t
        ]
        options = build["community.docker.docker_image_build"]
        self.assertEqual(options["name"], "drivelens-api")
        self.assertEqual(options["tag"], "{{ __drivelens_source.version }}")
        self.assertEqual(options["path"], "{{ drivelens_src_dir }}/api")
        self.assertEqual(options["dockerfile"], "Dockerfile")
        self.assertEqual(options["platform"], ["linux/arm64"])
        # An image under this tag is reused, so a second run builds nothing.
        self.assertEqual(options.get("rebuild", "never"), "never")

    def test_container_removes_images_of_other_tags(self):
        removals = [
            t
            for t in tasks("container.yml")
            if t.get("community.docker.docker_image", {}).get("state") == "absent"
        ]
        self.assertEqual(len(removals), 1)
        self.assertIn("__drivelens_source.version", str(removals[0]))
```

`VARS` の `__drivelens_image` を `__drivelens_source: {"version": "v1.7.0", "commit": "abc"}` に替え、`ComposeTest.test_compose_hardens_the_container` が期待するイメージを `"drivelens-api:v1.7.0"` にする。

- [ ] **Step 2: 失敗を確かめる。** Run: `uv run --with pytest --with ansible-core pytest tests/test_drivelens.py -q`。Expected: `SourceTest` は `source.yml` が無くて FileNotFoundError、`ContainerBuildTest` は該当タスクが無くて ValueError、`test_role_uses_no_prebuilt_artifacts` は `container.yml` と `web.yml` の `drivelens-build` で FAIL、`ComposeTest` はイメージ名の違いで FAIL。
- [ ] **Step 3: 実装する。** `source.yml` は `source | Resolve aged tag`（`set_fact`）と `source | Check out repository`（テストどおりの `ansible.builtin.git`）。`container.yml` は `import_tasks: source.yml`、compose ディレクトリ、`container | Build image`（check mode でチェックアウトが無いときは飛ばして debug で理由を出す。ベースイメージがタグ参照で `aged_release` の外になることをコメントに書く）、compose ファイル、起動（`pull: never`）、`container | List images`（`docker image ls drivelens-api --format '{{.Tag}}'`、モジュールが無い理由をコメント、`changed_when: false`）、`container | Remove other images`（`community.docker.docker_image`、`state: absent`、今のタグ以外をループ）。イメージのタグが変わるとコンテナは compose で作り直されるので、ビルドにハンドラーは付けない。
- [ ] **Step 4: 通ることを確かめる。** Run: `uv run --with pytest --with ansible-core pytest tests/test_drivelens.py -q`。Expected: `web.yml` を見る2つの subTest（`test_builders_import_the_source_first` と `test_role_uses_no_prebuilt_artifacts` の `tasks/web.yml`）だけ FAIL し、ほかは PASS。この2つは Task 11 で通る。
- [ ] **Step 5: コミット。** `git commit -m "feat(drivelens): build the API image from upstream tags"`

### Task 11: Web アプリのビルド

**Files:**
- Create: `roles/drivelens/files/web.Dockerfile`
- Modify: `roles/drivelens/tasks/web.yml`（全面）
- Modify: `tests/test_drivelens.py`

**Interfaces:**
- Consumes: Task 10 の `source.yml`、`__drivelens_source`、`drivelens_src_dir`。Task 3 の `drivelens_web_dir`。site の `supply_chain_cooldown_environment`。
- Produces: `/srv/drivelens/web/<tag>/index.html` ほか `dist-web/` の中身、`/srv/drivelens/web/current`（Task 5 の DocumentRoot）。

- [ ] **Step 1: テストを書き換える。** `test_web_lookup_pins_the_asset` を消し、`test_web_switches_by_symlink` から `unarchive` の検査を消してリンクの検査（`state: link`、`dest`、相対の `src`）だけ残す。次を足す。

```python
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
```

- [ ] **Step 2: 失敗を確かめる。** Run: `uv run --with pytest --with ansible-core pytest tests/test_drivelens.py -q`。Expected: `WebBuildTest` の Dockerfile 2件は FileNotFoundError、ほかの2件は文字列が無いか該当タスクが無くて FAIL / ValueError。
- [ ] **Step 3: 実装する。** `web.Dockerfile` はテストの順で、`COPY --chown=node:node app/ /src/app/` と `WORKDIR /src/app` を足す。`web.yml` は `import_tasks: source.yml`、Node イメージの解決（`__drivelens_node_image`）、web ディレクトリ、Dockerfile を `{{ drivelens_data_dir }}/web.Dockerfile` へコピー、`web | Check built release`（`stat` で `{{ drivelens_web_dir }}/{{ __drivelens_source.version }}/index.html`、register `__drivelens_web_built`）、`web | Build web app`（`dockerfile` はコピー先の絶対パス、`name: drivelens-web`、`tag` はタグ、`when` は `not __drivelens_web_built.stat.exists` と、check mode でチェックアウトが無いときに飛ばす条件）、リンク、古いタグのディレクトリの削除（今の find と file absent を流用。アーカイブのパターンは消す）。
- [ ] **Step 4: 通ることを確かめる。** Run: `uv run --with pytest --with ansible-core pytest tests/test_drivelens.py -q`。Expected: 全部 PASS（Task 10 で残った `web.yml` の subTest も通る）。
- [ ] **Step 5: 全体の確認。** Run: `uv run --with pytest --with ansible-core pytest tests -q` と `uvx --with pre-commit-uv==4.3.0 pre-commit@4.6.2 run --all-files --show-diff-on-failure`。Expected: どちらも失敗なし。
- [ ] **Step 6: コミット。** `git commit -m "feat(drivelens): build the web app from upstream tags"`

### Task 12: AGENTS.md の例の削除

**Files:**
- Modify: `AGENTS.md`

- [ ] **Step 1:** Task 1 で足した Update Policy の一文から「, such as `rewse/drivelens-build`,」を消す。規則自体は残す。
- [ ] **Step 2:** Run: `rg -n 'drivelens-build' AGENTS.md`。Expected: 出力なし。pre-commit も通す。
- [ ] **Step 3:** コミット: `docs(agents): drop the retired rebuild example`

### Task 13: 片付けと main への取り込み

- [ ] **Step 1:** ユーザーに言葉で確認してから、`ghcr.io/rewse/drivelens-api` パッケージ（`gh api -X DELETE /user/packages/container/drivelens-api`）と、リポジトリ `rewse/drivelens-build`（`gh repo delete rewse/drivelens-build --yes`）を削除する。`delete_repo` や `delete:packages` のスコープが無ければ `gh auth refresh -s delete_repo,delete:packages` をユーザーに頼む。`~/git/drivelens-build` の手元のクローンを消すかもユーザーに聞く。
- [ ] **Step 2:** `~/git/actions` で `git revert --no-edit 62826c2` し、ユーザーの確認後に main へ push する。Expected: `pullfrog/configure.sh` の一覧から `drivelens-build` が消え、`pullfrog/pre-push/drivelens-build.sh` が無くなる。
- [ ] **Step 3:** spec と plan を `docs/superpowers/archive/specs/` と `docs/superpowers/archive/plans/` へ `git mv` するコミットを作る。
- [ ] **Step 4:** ansible-playbooks のブランチを push して PR を作る（push と PR 作成は別のコマンドで、直前にユーザーに確認）。タイトルは `feat(drivelens): self-host DriveLens`。マージはユーザーの指示を待つ。
