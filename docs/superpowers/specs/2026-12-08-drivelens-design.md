# DriveLens の導入

## 目的

[DriveLens](https://github.com/zzflsxygod/drivelens) は TeslaMate のデータをスマホ向けの PWA で見せるツールで、TeslaMate の DB を読む API サーバー（drivelens-api、Rust）と静的な Web アプリからなる。これを fox に置き、外出先のスマホから `https://drivelens.rewse.jp` で使えるようにする。

開発者は個人で、信用できるかどうか分からない。公式の Web アプリ（ `https://drivelens-app.oharuru.com` ）は、配る JS をいつでも、利用者ごとにでも差し替えられる。その JS はブラウザの中で走行ルートや位置履歴を受け取り、CSP `connect-src 'self' https:` のもとで任意の https 先へ送れる。送信はブラウザから相手へ直接流れるので、fox のログには残らない。公式の API イメージにも同じことが言え、DB を読む権限と外向き通信の両方を持つ。そこで、どちらも上流のソースから自前でビルドし、配信もこちらで行う。

## ゴール

- 外出先のスマホから `https://drivelens.rewse.jp` を開き、DriveLens の全機能（走行、充電、旅程、月次レポート、バッテリー、通知）を使える。
- ブラウザで動く DriveLens のコードが裏で行う通信（fetch、XHR、WebSocket、beacon、画像）は、fox と地図タイルのホストにしか届かない。ページ移動（`location.href`、`window.open`）による送信は CSP で止められないので受け入れる。この送信は画面がアプリの外へ移るので、目に見える形でしか起きない。WebRTC の接続（STUN/TURN）もどの CSP の指示子でも止められず、目にも見えないが、cooldown で割り切る範囲として受け入れる。DNS のプリフェッチは `X-DNS-Prefetch-Control: off` で止める。
- 上流の新しいリリースは、上流での公開から `supply_chain_cooldown_days` を過ぎてから fox に入る。待っている間に上流がタグを取り下げたり付け替えたりしたら、そのリリースは入らない。
- 上流のコードは、fox のホスト上ではなくコンテナのビルドの中だけで動く。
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

- fox は Raspberry Pi 5（aarch64、Cortex-A76 4コア、8 GB、空き約 4.8 GB）で、Home Assistant や Frigate も動いている。上流の v1.7.0 は GitHub の arm ランナー（4 vCPU）で API が2分10秒、Web アプリが19秒でビルドできたので、fox では5〜10分と見込む。上流はほぼ週1回リリースする。
- 上流の `api/Dockerfile` は `rust:1-bookworm`、`tonistiigi/xx:1.6.1`、`gcr.io/distroless/cc-debian12:nonroot` をタグで参照し、ビルド時に取得する。これらは `aged_release` の外になる。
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

- GitHub Actions でビルドし、fox は成果物を取得するだけにする。fox に負荷がかからず apply も速いが、ビルド用リポジトリと CI の管理が増える。cooldown は自前でビルドした日から数えることになり、上流の取り下げを追う仕組みも別に要る。一度この方式で作ったが、下の方式に切り替えた。
- fox で上流のタグからビルドする（採用）。`aged_release` の `github-tag:` で上流のタグを解決するので、cooldown は上流のリリースから数え、タグが `main` に載っていること、待っている間に取り下げられていないことも毎回確かめられる。更新のたびに fox で5〜10分 CPU を使い、Frigate の検出が遅れることがあるのは受け入れる。

## 構成

```mermaid
flowchart LR
  U[zzflsxygod/drivelens<br>タグ] -.->|aged_release + git| SRC["/usr/local/src/drivelens"]
  SRC -->|docker build| C[drivelens-api コンテナ]
  SRC -->|docker build<br>Node コンテナ| S["/srv/drivelens/web"]
  P[スマホ] -->|https| CF[CloudFront + WAF]
  CF --> A[Apache on fox<br>drivelens.rewse.jp]
  A -->|静的ファイル| S
  A -->|/api/, /health| C
  C -->|drivelens| DB[(Aurora<br>teslamate DB)]
```

## fox 側（`drivelens` ロール）

TeslaMate とは独立したアプリなので、新しいロール `drivelens` にし、`home-primary.yml` のサービス層にアルファベット順で加える。`roles/filebrowser` を手本にする。

コンポーネント:

- `config`: `/srv/drivelens` と環境ファイル `/srv/drivelens/drivelens.env`（`0600`）を置く。中身は `DATABASE_URL`、`API_TOKEN`、`DRIVELENS_CORS_ORIGINS=https://drivelens.rewse.jp`、`DRIVELENS_OWNER_KEY_MODE=pair-only`、`DRIVELENS_TRUST_PROXY_HEADERS=true`、`DRIVELENS_VAPID_SUBJECT=mailto:<admin_email>`、`RUST_LOG=info`。`DATABASE_URL` は TLS 必須（`sslmode=verify-full`）で Aurora に接続する。CA は TeslaMate と同じ Amazon RDS の CA バンドルを使う。
- ソースの取得（`container` と `web` の両方が最初に行う）: `aged_release` の `github-tag:zzflsxygod/drivelens`（`branch='main'`、cooldown は既定）でタグとコミットを解決し、`/usr/local/src/drivelens` にそのコミットをチェックアウトする。API と Web アプリは同じタグから作る。
- `container`（`update` タグ付き）: チェックアウトの `api/` を上流の `api/Dockerfile` で `docker build` し、ローカルのイメージ `drivelens-api:<tag>` にする。そのタグのイメージがすでにあればビルドしない。`/etc/compose/drivelens/compose.yaml`（`name: drivelens`）でコンテナを動かす。ポートは `127.0.0.1` のみに公開し、`read_only: true`、`no-new-privileges`、`cap_drop: all` にする。新しいタグに切り替えたら、古い `drivelens-api` のイメージを消す。
- `web`（`update` タグ付き）: ロールが持つ Dockerfile で、`aged_release` で解決した Node 24 のイメージ（`tag@digest`）の中で `npm ci` と `npm run build:web` を実行し、`dist-web/` の中身を `/srv/drivelens/web/<tag>/` に書き出す。`npm` には `supply_chain_cooldown_environment` の値をビルド引数で渡す。`/srv/drivelens/web/current` をそのタグへのシンボリックリンクにし、古いタグのディレクトリを消す。上流の npm パッケージのスクリプトはこのビルドコンテナの中だけで動く。
- `apache`: `drivelens.rewse.jp.conf.j2` の vhost を置く。
  - `/api/` と `/health` を API へプロキシし、それ以外は `/srv/drivelens/web` を配る。存在しないパスは `index.html` を返す（SPA）。
  - `RequestHeader unset CF-Connecting-IP` と `RequestHeader unset X-Real-IP` で、クライアントが付けたヘッダーを消す。`X-Forwarded-For` は mod_remoteip が CloudFront 分を取り除き、mod_proxy が右端にクライアントのアドレスを足す。
  - CSP は上流の `app/web-public/_headers` を元にし、`connect-src` を `'self' https://tiles.openfreemap.org https://tile.openstreetmap.org` に絞る。そのほかの値（`script-src 'self'`、`frame-ancestors 'none'` など）は上流と同じにする。`X-Content-Type-Options`、`Referrer-Policy: no-referrer`、`Permissions-Policy`、`Strict-Transport-Security` も付ける。
  - キャッシュ制御も上流の `_headers` に合わせ、`/assets/*` を immutable、`index.html`、`sw.js`、`manifest.webmanifest` を `no-cache` にする。
- `fail2ban`: `other_vhosts_access.log` の `drivelens.rewse.jp` で `/api/` が 401 または 429 を返した行を数える filter と jail を置く。403 は正しいトークン（読み取り専用の端末、`pair-only` 下のサーバートークン）にしか返らないので数えない。jail は filebrowser と同じく `action_` と `apache-deny` を使う。`tests/test_fail2ban_apache.py` の一覧に加える。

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
- AGENTS.md の Update Policy: 上流をそのまま再ビルドするだけのこのアカウントのリポジトリやイメージは第三者のものとして扱い、cooldown をかけると書き足す（このアカウントに今その例はないので、例の名前は書かない）。Subdomains の pentest 先を `~/git/security-agent` から、移転先の `~/git/security-findings` に直す。
- 先に作った `rewse/drivelens-build`（リポジトリと `ghcr.io/rewse/drivelens-api` パッケージ）を削除し、`rewse/actions` の Pullfrog 設定（`configure.sh` の一覧と `pullfrog/pre-push/drivelens-build.sh`）を元に戻す。

## 導入時のバージョン

cooldown は最初から守る。2026-12-08 時点で cooldown を満たす最新は v1.5.0（2026-11-13 公開）なので、導入はこの版から始まり、v1.6.0 以降は cooldown を過ぎると順に入る。DB の権限はこの版が読むテーブルにも足りることを導入時に確かめる。

## 確認

- `curl` で `/health` が答え、`/api/` がトークンなしで 401 を返す。
- 偽の `CF-Connecting-IP` を付けた失敗が、fail2ban で送信元アドレスとして数えられる。
- `Origin: https://drivelens-app.oharuru.com` を付けた preflight に、`Access-Control-Allow-Origin` が返らない。
- スマホで 5G から `https://drivelens.rewse.jp` を開き、端末を登録して、ホーム、走行、充電、地図が表示される。通知を有効にし、走行後に Push が届く。
- ブラウザの開発者ツールで、fox と地図タイル以外への通信がないこと、CSP 違反の報告がないことを確かめる。
- playbook の2回目が `changed=0` になる。

## 実装者に任せること

- ロール内のタスク分割の細部、ハンドラー名、ポート番号。
- ソースの取得を `container` と `web` で共有する方法（共通のタスクファイルを両方から import するなど）。
- ビルドのタイムアウトと、check mode でビルドを飛ばすときの扱い。
- fail2ban の filter の正規表現と、401 に加えて数えるステータス。
- Web アプリのファイルの展開方法（古いアセットを残すか消すか）。
