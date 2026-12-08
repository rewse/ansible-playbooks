# DriveLens の導入

## 目的

[DriveLens](https://github.com/zzflsxygod/drivelens) は TeslaMate のデータをスマホ向けの PWA で見せるツールで、TeslaMate の DB を読む API サーバー（drivelens-api、Rust）と静的な Web アプリからなる。これを fox に置き、外出先のスマホから `https://drivelens.rewse.jp` で使えるようにする。

開発者は個人で、信用できるかどうか分からない。公式の Web アプリ（ `https://drivelens-app.oharuru.com` ）は、配る JS をいつでも、利用者ごとにでも差し替えられる。その JS はブラウザの中で走行ルートや位置履歴を受け取り、CSP `connect-src 'self' https:` のもとで任意の https 先へ送れる。送信はブラウザから相手へ直接流れるので、fox のログには残らない。公式の API イメージにも同じことが言え、DB を読む権限と外向き通信の両方を持つ。そこで、どちらも上流のソースから自前でビルドし、配信もこちらで行う。

## ゴール

- 外出先のスマホから `https://drivelens.rewse.jp` を開き、DriveLens の全機能（走行、充電、旅程、月次レポート、バッテリー、通知）を使える。
- ブラウザで動く DriveLens のコードが裏で行う通信（fetch、XHR、WebSocket、beacon、画像）は、fox と地図タイルのホストにしか届かない。ページ移動（`location.href`、`window.open`）による送信は CSP で止められないので受け入れる。この送信は画面がアプリの外へ移るので、目に見える形でしか起きない。
- 動作確認の後は、上流の新しいリリースが `supply_chain_cooldown_days` を過ぎてから fox に入る。
- drivelens-api は TeslaMate のテーブルのうち使うものしか読めず、TeslaMate のデータを書き換えられない。
- playbook の2回目の実行が `changed=0` になる。

## ゴールにしないこと

- 公式 Web アプリ、公式 API イメージ、ネイティブアプリ（Tauri、Android）の利用。
- 上流のソースの変更。ビルドは上流のタグをそのまま使う。
- 更新ごとのソースレビュー。cooldown で割り切る。
- drivelens-api の外向き通信の制限。天気（Open-Meteo）と Web Push のために外へ出るので、サーバー側から送信される余地は残る。cooldown で割り切る範囲とする。

## アンチゴール

- 公式の oharuru.com が、fox の API を呼べる状態になること。
- DriveLens のトークンだけが入口の守りになり、総当たりを止める層がないこと。

## 制約

- fox は Raspberry Pi（aarch64、4コア、8 GB）で、Home Assistant や Frigate も動いている。Rust のリリースビルドをここで回すと数十分かかり、ほかのサービスに響く。
- TeslaMate の DB は Aurora（rewse-pg）にあり、TeslaMate コンテナとは別の場所にある。上流の `deploy/docker-compose.drivelens.yml` は TeslaMate と同じ Compose プロジェクトの `database` サービスを前提にしているので、そのままは使えない。
- 上流の `deploy/setup.sql` は `public` スキーマの全テーブルに SELECT を付け、将来のテーブルにも既定権限で SELECT を付ける。TeslaMate の Tesla トークンは `private` スキーマにあり、どちらの対象にもならない。
- drivelens-api v1.7.0 が読む TeslaMate のテーブルは `addresses`、`cars`、`charges`、`charging_processes`、`drives`、`geofences`、`positions`、`states`、`updates`。`drivelens` スキーマには自分のテーブル（場所の別名、費用、旅程、Push 購読、端末トークン、VAPID 鍵、天気キャッシュ）を起動のたびに作り、更新する。`cars`、`addresses`、`drives`、`charging_processes` には外部キーのため `REFERENCES` が要る。
- API の既定の CORS 許可先は公式 Web アプリのオリジンである。
- `DRIVELENS_TRUST_PROXY_HEADERS=true` のとき、API は接続元がプライベートアドレスなら `CF-Connecting-IP`、`X-Forwarded-For` の右端、`X-Real-IP` の順でクライアントのアドレスを取る。`CF-Connecting-IP` はクライアントが自由に付けられるので、Apache で消す必要がある。
- Web アプリは MapLibre で `https://tiles.openfreemap.org` からスタイルとベクタータイルを fetch し、失敗したら `https://tile.openstreetmap.org` のラスタータイルを使う。地図を表示した範囲は、これらのホストに伝わる。
- Web アプリはルート（`/`）に置く前提で、`/sw.js`、`manifest.webmanifest`、アセットをルートからの絶対パスで参照する。
- アプリは `Authorization: Bearer` で端末トークンを送るので、Apache の Basic 認証は前に置けない。
- ansible-playbooks は公開リポジトリだが、ホスト名や `rewse.jp` は既にリポジトリ内で使われているので伏せない。1Password の値は Secret Reference だけを書く。

## 方式の検討

Web アプリ:

- 公式の Web アプリを使う。上流が正式に支える使い方で、作業は小さい。ただし配られる JS を外から検証できず、データとトークンを抜かれても気づけない。目的に反するので不採用。
- 上流のソースからビルドし、fox の Apache で同じオリジンから配る（採用）。CSP をこちらで決められるので、仮にコードに悪意があっても外への送信を止められる。上流はこの形を非公式・未テストとしている。

入口:

- 自宅と VPN に限定する（`Require ip`）。作業も公開範囲も小さいが、見るたびにスマホの VPN をつなぐ必要がある。
- CloudFront と WAF を通してインターネットに公開する（採用）。外出先からそのまま使える。認証は DriveLens の端末トークンに任せ、fail2ban と WAF のレート制限で総当たりを止める。

ビルドの場所:

- fox で `docker build` と `npm run build:web` を行う。外に新しいリポジトリは要らないが、更新のたびに Pi で重いビルドが走り、Dockerfile のベースイメージ（`rust:1-bookworm`、distroless）が `aged_release` の外になる。
- GitHub Actions でビルドし、fox は成果物を取得するだけにする（採用）。fox に負荷がかからず、apply も速い。成果物は `aged_release` で普段どおり cooldown 付きで解決できる。上流をそのまま再ビルドするだけのリポジトリは「このアカウントが持つリポジトリ」に含めず、第三者のものとして cooldown をかける。この解釈は AGENTS.md の Update Policy に書き足す。

## 構成

```mermaid
flowchart LR
  subgraph GitHub
    U[zzflsxygod/drivelens<br>タグ] -->|定期ワークフロー| B[rewse/drivelens-build]
    B --> I[ghcr.io/rewse/drivelens-api]
    B --> W[リリースアセット<br>drivelens-web]
  end
  P[スマホ] -->|https| CF[CloudFront + WAF]
  CF --> A[Apache on fox<br>drivelens.rewse.jp]
  A -->|静的ファイル| S["/srv/drivelens/web"]
  A -->|/api/, /health| C[drivelens-api コンテナ]
  C -->|drivelens| DB[(Aurora<br>teslamate DB)]
  I -.->|aged_release| C
  W -.->|aged_release| S
```

## ビルド用リポジトリ

`rewse/drivelens-build` を公開リポジトリとして作る。作成、リポジトリの設定、ワークフロー、Dependabot、pre-commit は github-config スキルに従う。中身はワークフローと README だけで、上流のコードは置かない。GitHub のフォークにしないのは、定期ワークフローがデフォルトブランチにしか置けず、フォークのデフォルトブランチに手を入れることになるからである。

- 定期ワークフロー（1日1回と手動実行）が上流の `v*` タグを列挙し、まだビルドしていないタグを順にビルドする。ビルドするのは、プレリリースでないリリースが公開されていて、タグのコミットが上流の `main` に含まれるタグだけにする。`aged_release` の `github-tag:` がタグに求める条件に合わせるためである（実装者の判断）。
- cooldown の起点は `rewse/drivelens-build` 側の公開時刻になる。上流が待っている間にリリースを取り下げても届くように、ワークフローは毎回、ビルド済みのタグが上流にまだあり、リリースノートの SHA を指しているかを確かめる。消えたか付け替えられたタグは、リリースとイメージのバージョンを削除し、fox が解決できないようにする（実装者の判断、導入の段階 2 で加える）。
- 各タグについて、上流をそのタグでチェックアウトし、`api/Dockerfile` で linux/arm64 のイメージをビルドして `ghcr.io/rewse/drivelens-api:<tag>` に push する。ランナーは `ubuntu-24.04-arm`。
- 同じタグの `app/` で `npm ci` と `npm run build:web` を実行し、`dist-web/` を `drivelens-web-<tag>.tar.gz` にまとめる。`rewse/drivelens-build` に同じ名前のタグとリリースを作り、アセットとして添付する。GitHub がアセットの sha256 を記録する。
- リリースノートに、上流のタグが指していたコミット SHA を書く。
- イメージとアセットは AGPL-3.0 の上流ソースそのままなので、README に上流へのリンクとライセンスを書く。上流の README はフォークに別の名前とロゴを求めているが、ここではソースを変えないので名前はそのまま使う。
- ワークフローのアクションはコミット SHA で固定し、Dependabot の cooldown を他のリポジトリと揃える。

## fox 側（`drivelens` ロール）

TeslaMate とは独立したアプリなので、新しいロール `drivelens` にし、`home-primary.yml` のサービス層にアルファベット順で加える。`roles/filebrowser` を手本にする。

コンポーネント:

- `config`: `/srv/drivelens` と環境ファイル `/srv/drivelens/drivelens.env`（`0600`）を置く。中身は `DATABASE_URL`、`API_TOKEN`、`DRIVELENS_CORS_ORIGINS=https://drivelens.rewse.jp`、`DRIVELENS_OWNER_KEY_MODE=pair-only`、`DRIVELENS_TRUST_PROXY_HEADERS=true`、`DRIVELENS_VAPID_SUBJECT=mailto:<admin_email>`、`RUST_LOG=info`。`DATABASE_URL` は TLS 必須（`sslmode=verify-full`）で Aurora に接続する。CA は TeslaMate と同じ Amazon RDS の CA バンドルを使う。
- `container`（`update` タグ付き）: `aged_release` で `oci:ghcr.io/rewse/drivelens-api` を `tag@digest` に解決し、`/etc/compose/drivelens/compose.yaml`（`name: drivelens`）でコンテナを動かす。ポートは `127.0.0.1` のみに公開し、`read_only: true`、`no-new-privileges`、`cap_drop: all` にする。
- `web`（`update` タグ付き）: `aged_release` で `github-release:rewse/drivelens-build` の `drivelens-web-{version}.tar.gz` を sha256 付きで解決し、`/srv/drivelens/web` に展開する。API と Web アプリは同じタグを使う。
- `apache`: `drivelens.rewse.jp.conf.j2` の vhost を置く。
  - `/api/` と `/health` を API へプロキシし、それ以外は `/srv/drivelens/web` を配る。存在しないパスは `index.html` を返す（SPA）。
  - `RequestHeader unset CF-Connecting-IP` と `RequestHeader unset X-Real-IP` で、クライアントが付けたヘッダーを消す。`X-Forwarded-For` は mod_remoteip が CloudFront 分を取り除き、mod_proxy が右端にクライアントのアドレスを足す。
  - CSP は上流の `app/web-public/_headers` を元にし、`connect-src` を `'self' https://tiles.openfreemap.org https://tile.openstreetmap.org` に絞る。そのほかの値（`script-src 'self'`、`frame-ancestors 'none'` など）は上流と同じにする。`X-Content-Type-Options`、`Referrer-Policy: no-referrer`、`Permissions-Policy`、`Strict-Transport-Security` も付ける。
  - キャッシュ制御も上流の `_headers` に合わせ、`/assets/*` を immutable、`index.html`、`sw.js`、`manifest.webmanifest` を `no-cache` にする。
- `fail2ban`: `other_vhosts_access.log` の `drivelens.rewse.jp` で `/api/` が 401 または 403 を返した行を数える filter と jail を置く。jail は filebrowser と同じく `action_` と `apache-deny` を使う。`tests/test_fail2ban_apache.py` の一覧に加える。

秘密情報は 1Password の `ansible` vault に置き、Secret Reference をロールの `vars/main.yml` に書く。

- `PostgreSQL - drivelens`: DB ロールのユーザー名とパスワード。
- `DriveLens`: `API_TOKEN`（`openssl rand -hex 24`）。

## DB の初期化

`grafana_ro` と同じく、一回だけ手で行い、ロールの対象にしない。TeslaMate の所有者ロールで Aurora に接続し、上流の `setup.sql` を次のように変えて流す。

- `GRANT SELECT ON ALL TABLES IN SCHEMA public` と `ALTER DEFAULT PRIVILEGES` を、制約に挙げた9テーブルへの `GRANT SELECT` に置き換える。
- ログインロールの名前を上流の `drivelens_ro` から `drivelens` に変える。DriveLens は接続文字列のユーザー名でロールを決めるので、名前が変わっても動く。
- `REFERENCES` の付与、`drivelens` スキーマの作成と所有、`CONNECT` と `USAGE` は上流と同じにする。

上流が新しいテーブルを読むようになると、そのクエリは権限エラーになる。リリースノートと API のログで気づいたら、手で `GRANT` を足す。

## 周辺の変更

AGENTS.md の Subdomains の手順に従う。

- `~/git/cloudfront-waf`: `drivelens` を `Aliases`、`SUBDOMAINS`、テスト、README、docs/setup.md の一覧と数に加えてデプロイし、`switch-dns.sh cloudfront` で公開 DNS を作る。WAF の `RateLimitLogin` は既に `/api/auth/` を含むので変えない。
- UniFi: `drivelens.rewse.jp` を `fox.rewse.jp` に向ける CNAME の DNS ポリシーを加える。
- `~/git/security-findings`: `drivelens.rewse.jp` の pentest を加え、ドメインを検証する。
- AGENTS.md の Update Policy: 上流をそのまま再ビルドするだけのこのアカウントのリポジトリやイメージは第三者のものとして扱い、cooldown をかけると書き足す。Subdomains の pentest 先を `~/git/security-agent` から、移転先の `~/git/security-findings` に直す。

## 導入の段階

cooldown の起点は `rewse/drivelens-build` 側の公開時刻なので、初回にまとめてビルドした成果物は全部が同じ日付になり、cooldown を守ると数日は fox に入れられない。動作確認を先に済ませるため、二段階で導入する。

1. `container` と `web` の `aged_release` を `days=0` にして導入し、「確認」の項目を済ませる。`days=0` の箇所には、一時的な例外であることをコメントで書く。
2. 確認が済んだら `days` の指定を外して `supply_chain_cooldown_days` に戻す。この段階には、タグの取り下げを追うワークフローの処理も含める。

## 確認

- `curl` で `/health` が答え、`/api/` がトークンなしで 401 を返す。
- 偽の `CF-Connecting-IP` を付けた失敗が、fail2ban で送信元アドレスとして数えられる。
- `Origin: https://drivelens-app.oharuru.com` を付けた preflight に、`Access-Control-Allow-Origin` が返らない。
- スマホで 5G から `https://drivelens.rewse.jp` を開き、端末を登録して、ホーム、走行、充電、地図が表示される。通知を有効にし、走行後に Push が届く。
- ブラウザの開発者ツールで、fox と地図タイル以外への通信がないこと、CSP 違反の報告がないことを確かめる。
- playbook の2回目が `changed=0` になる。

## 実装者に任せること

- ロール内のタスク分割の細部、ハンドラー名、ポート番号。
- ビルド用ワークフローの細部（ビルド済みタグの判定方法、キャッシュ）。
- fail2ban の filter の正規表現と、401 に加えて数えるステータス。
- Web アプリのファイルの展開方法（古いアセットを残すか消すか）。
