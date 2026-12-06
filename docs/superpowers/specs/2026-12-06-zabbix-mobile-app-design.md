# Zabbix 公式モバイルアプリへの移行

## 目的

iPhone での Zabbix の通知を、有償の IntelliTrend Mobile から Zabbix 8.0 の公式モバイルアプリ（無償）に移す。公式アプリは fox から Zabbix 社の中継サービス（Zabbix Bridge）へ外向きに接続して動くので、IntelliTrend Mobile のためにインターネットへ開いている `zabbix.rewse.jp` の Web 画面と API を閉じられる。

使い方はプッシュ通知が中心で、アプリの画面で操作することはほとんどない。障害の発生（problem）と復旧（resolved）が届けば十分である。

## ゴール

- 公式アプリで、全ホストの障害と復旧のプッシュ通知を受け取れる。
- `zabbix.rewse.jp` の `/zabbix`（Web 画面と API）に、自宅、VPN、オフィス以外から届かない。
- IntelliTrend Mobile 用に Zabbix に作ったもの（メディアタイプ、ユーザー、ロール、ユーザーグループ、API トークン）がなくなる。

## ゴールにしないこと

- アプリでのグラフ、ダッシュボード、ホストやアイテムの閲覧。公式アプリにはない機能で、使っていない。
- `zabbix.rewse.jp` を CloudFront と DNS から外すこと（検討した案 B）。
- 公式 MCP サーバーへの切り替え。アイテムやトリガーを作れないため、initMAX 版を使い続ける。
- メール通知の変更。既存のアクションのメール送信と宛先はそのままにする。

## 失敗とみなすこと

- fox に新しい着信ポートを開ける、または adapter の待ち受けがループバック以外から届く。
- ポートが衝突して zabbix-mcp（`127.0.0.1:8081`）が止まる。
- オフィスから Zabbix の Web 画面を使えなくなる。
- 公式アプリで通知が届くことを確かめる前に IntelliTrend Mobile を止める。
- 利用者に代わってエージェントが EULA に同意する。

## 前提と制約

- Zabbix は 8.0.0 で、fox（Ubuntu 24.04、arm64）で動いている。`zabbix-bridge-adapter` パッケージ（8.0.0）は、zabbix_server と zabbix_agent が入れる Zabbix 8.0 の apt リポジトリにある。
- adapter が Zabbix Bridge へ接続するのは外向きの HTTPS と gRPC（443）だけである。Zabbix server から adapter への接続（`ListenPort`、既定 10054）と adapter から Zabbix API への接続は fox の中で閉じる。
- adapter のヘルスチェック用ポート（`ListenHealthPort`）は、指定しなくても既定の 8081 で起動し、zabbix-mcp とぶつかると adapter ごと終了する（8.0.0 で確認）。そのため 10055 を指定する。
- プッシュ通知は adapter 1 台あたり 1 日 500 件まで（端末数 × 件数）。直近 30 日の障害は 106 件（1 日あたり約 3.5 件）なので、復旧を含めても上限より十分少ない。
- adapter の起動には EULA（版 `2026-09-29`）への同意が必要である。同意は `zabbix_bridge_adapter license accept --non-interactive --version <版>` で行い、利用者が本文を読んで同意を決める。
- adapter は登録状態と暗号鍵を `DataDir`（`/var/lib/zabbix-bridge-adapter`、0700）に保存する。失うと同じ Zabbix server を登録し直せないことがあるため、このディレクトリをロールの管理で消してはならない。
- パッケージは `/etc/zabbix/zabbix_bridge_adapter.conf` に `AllowedAPIMethods` の最小セット（アプリが必要とする 12 メソッド）を書いて配布する。`/etc/zabbix/zabbix_bridge_adapter.d/90-local.conf` はローカルの上書き用、`50-setup.conf` は `zabbix_bridge_adapter setup` が書き込むファイルである。
- 公式アプリの端末は Zabbix のユーザーに結び付く。必要なロールの最小権限は [Secure mobile access](https://www.zabbix.com/documentation/current/en/app/secure_mobile_access) にある。
- fox は `rewse.jp` を自分のグローバル IPv6 に解決し、Apache の既定 vhost で `/zabbix/api_jsonrpc.php` を `home_public_ipv6` からの接続として受ける。zabbix-mcp も同じ経路で API を呼んでいる。
- このリポジトリは公開されている。秘密の値は 1Password の Secret Reference で参照する。

## 検討した案

外部公開の閉じ方として二つを比べ、利用者は A を選んだ。

| 案 | 内容 | トレードオフ |
|---|---|---|
| A（採用） | `zabbix.rewse.jp` を CloudFront に残したまま、vhost の `/zabbix` を既定 vhost と同じ接続元に限る | オフィスから Web 画面をそのまま使える。CloudFront、WAF、DNS は変えずに済む |
| B | `zabbix.rewse.jp` を CloudFront と公開 DNS から外す | インターネットからの経路自体がなくなる。オフィスから使う経路も消え、cloudfront-waf、UniFi DNS まで変更が広がる |

アプリとしては IntelliTrend Mobile の無料版（プッシュ通知が無料になった）も比べた。無料版でも iPhone から API へ直接つなぐ必要があり、外部公開を閉じられないため採らない。

## 設計

### 全体の流れ

```mermaid
flowchart LR
    server[zabbix-server] -->|"http://127.0.0.1:10054/rpc"| adapter[zabbix-bridge-adapter]
    adapter -->|"https://rewse.jp/zabbix/api_jsonrpc.php"| api[Zabbix API on Apache]
    adapter -->|"HTTPS / gRPC 443"| bridge[Zabbix Bridge]
    bridge --> app[Zabbix mobile app on iPhone]
```

### ロール `zabbix_bridge_adapter`

adapter は独自の設定、サービス、ライフサイクルを持つので、新しいロール `zabbix_bridge_adapter` にする。`home-primary.yml` のサービス層に、名前順で `zabbix_mcp` の前に置く。

- `package`: Zabbix 8.0 の `zabbix-release` と `zabbix-bridge-adapter` を入れる。zabbix_server、zabbix_agent と同じく、系列を `zabbix_bridge_adapter_version: "8.0"` として固定し、zabbix_server と一緒に手で上げる理由をコメントに書く。
- `license`: `zabbix_bridge_adapter_eula_version` に書かれた版で `license accept` を実行する。利用者が同意した版だけを変数に書く。
- `config`: `90-local.conf` をテンプレートで置く。中身は `ServerId`、`ZabbixAPIURL=https://rewse.jp/zabbix/api_jsonrpc.php`、`ZabbixAPITLSConnect=verify_full`、OS の CA バンドルを指す `ZabbixAPITLSCAFile`、`ListenIP=127.0.0.1`、`ListenPort=10054`、`ListenHealthPort=10055`。`AllowedAPIMethods` はパッケージの最小セットをそのまま使い、ロールでは書かない。
- `service`: サービスを有効にして起動する。設定が変わったときはハンドラーで再起動する。

`zabbix_bridge_adapter setup` は使わない。fox で展開したバイナリ（8.0.0）を調べた結果、`setup` がするのは次の三つで、どれも adapter の動作に必須ではない。

- bootstrap ファイルの `ServerId` が接続先の Zabbix と合っているかを API で確かめる（`verifyServerID`）。
- 設定を `50-setup.conf` に書き出す。失敗したら元に戻す。
- EULA への同意を記録する。これは `license accept` と同じ処理である。

登録コードやトークンは要らず、adapter は起動時に `ServerId` を使って Zabbix Bridge に登録し、その状態を `DataDir` に保存する（ログに `instance with server id ...: enrolled` が出る）。公式の手順（[Set up Zabbix for the app](https://www.zabbix.com/documentation/current/en/app/set_up_zabbix)）も `setup` を使わず、設定ファイルの編集、`license accept`、サービスの起動だけで進む。

`setup` は一回きりの生成コマンドで、値を変えたときにもう一度流す条件や、2 回目の実行を `changed=0` に保つ方法を作り込む必要がある。そのため設定はすべて Ansible が `template` で管理する `90-local.conf` に書き、`50-setup.conf` はパッケージが置いた空のままにする。`setup` の `ServerId` の照合は、利用者が *Reports > System information* から値を写すときに一度確かめれば足りる。

EULA の同意状態は `zabbix_bridge_adapter license status` で確かめられる。同意済みなら `EULA "<版>" is accepted (SHA-256 ...)` と表示されるので、`license` コンポーネントはこれを見て、未同意のときだけ `license accept` を実行する。

`ServerId` は Zabbix の *Reports > System information* に出る値である。adapter が Zabbix Bridge へ登録するときの識別子になるので、公開リポジトリに直接書かず、1Password の `ansible` 保管庫に置いて Secret Reference で参照する（構築側の判断）。

### zabbix_server の変更

`server.yml` で `zabbix_server.conf` に `EnableMobileDevices=1` と `BridgeAdapterURL=http://127.0.0.1:10054/rpc` を設定する。adapter と server は同じホストにあり、待ち受けがループバックだけなので、TLS は使わない（`TLSConfig.Mode=none`）。

### Zabbix 内の設定（API で行う）

アクション、メディアタイプ、ユーザーは、このリポジトリでは Ansible でなく API で管理している。今回もそれに合わせ、zabbix-mcp のトークンで設定する。

- Push メディアタイプを有効にする（8.0 への移行で作られていればそれを使う）。
- 端末用のユーザーを新しく作る。ロールは公式ドキュメントの最小権限にする。UI、サービス、モジュール、API、アクションへのアクセスはすべてなし。ただし *Devices* は有効にし、*Acknowledge problems*、*Add problem comments*、*Change severity*、*Suppress problems*、*Close problems* だけを許す。ユーザーグループは Web 画面へのアクセスを無効にし、すべてのホストグループへの読み取りを与える。利用者自身の管理者ログインには端末を結び付けない。管理者ログインのロールは API を無効にしてあり、端末のために権限を広げたくないため（構築側の判断）。
- 端末はスーパー管理者が *Users > Devices* で登録し、利用者が iPhone で QR コードを読む。
- 通知は Push 専用のトリガーアクションを新しく作って送る。条件は付けず、全ホスト、全深刻度の障害で、端末用ユーザーへ Push メディアタイプで 1 回だけ送る（エスカレーションで繰り返さない）。復旧時の操作でも端末用ユーザーへ Push で送る。既存の 2 つのアクションは深刻度で分かれていて（`Mail alert - Warning` は Warning 以上、`Mail alert - Notification` は Information だけ）、Not classified を覆っていない。またエスカレーション間隔（2h、1h）を持つ。そこに操作を足すと漏れや重複が出るうえ、メールのアクションに手を入れることになるため、別のアクションにする（構築側の判断）。端末用ユーザーの Push メディアは全深刻度、常時有効にする。

### `zabbix.rewse.jp` を閉じる

`roles/zabbix_server/templates/zabbix.rewse.jp.conf.j2` の `/zabbix` の `Require all granted` をやめ、既定 vhost と同じ制限にする。Web 画面は `zabbix-api.conf.j2` の `/zabbix` と同じ接続元（ループバック、自宅、オフィス）、API は `/zabbix/api_jsonrpc.php` と同じ接続元（ループバックと自宅）に限る。vhost の `<Location>` はサーバー全体の `<Location>` のあとに合成されるため、API の制限も vhost の中に書き直す必要がある。ログインページの `<If>` と `AcceptPathInfo Off` は残す。テンプレートと `zabbix-api.conf.j2` のコメントにある IntelliTrend Mobile の記述は、今の構成に合わせて書き直す。`tests/test_internet_exposure.py` の `zabbix.rewse.jp` の期待値も変える。

CloudFront の alias、WAF のレート制限（`RateLimitLogin` の `/zabbix/index`、`RateLimitZabbixApi`）、fail2ban の `zabbix-web` はそのまま残す。WAF のコメントにある IntelliTrend Mobile の記述は、cloudfront-waf 側で直す。

インターネットから届かなくなるので、`~/git/security-findings`（旧 security-agent）の `zabbix.rewse.jp` の月次ペンテスト（毎月 13 日）を外す。対象ドメイン、ペンテスト、スケジュール、テストと README の一覧を消してデプロイし、`_aws_securityagent-challenge.zabbix` の TXT レコードを消す。

### IntelliTrend Mobile の廃止

公式アプリで障害と復旧の通知が届いたことを利用者が確かめてから行う。

- Zabbix: メディアタイプ `IntelliTrend Mobile`、ユーザー `intellitrend-mobile`、ロール `IntelliTrend Mobile`、ユーザーグループ `IntelliTrend Mobile` を消す。`intellitrend-mobile` の API トークンはユーザーと一緒に消える。管理者ログインに残っている IntelliTrend Mobile のメディアも消す。
- 1Password: `ansible` 保管庫の「Zabbix - IntelliTrend Mobile」を、利用者の確認を取ってからアーカイブする。
- 利用者が行う: IntelliTrend Mobile のサブスクリプションの解約と、アプリの削除。

### 作業の順番

1. 利用者が EULA を読んで同意を決め、`ServerId` を 1Password に置く。
2. ロール `zabbix_bridge_adapter` と zabbix_server の設定を fox に適用し、adapter が Zabbix Bridge に登録できたことをログで確かめる。
3. Zabbix 内の設定（Push メディアタイプ、端末用ユーザー、Push 用アクション）をして、利用者が iPhone で端末を登録する。
4. メディアタイプのテストと、実際の障害と復旧の通知が iPhone に届くことを、利用者と一緒に確かめる。
5. `zabbix.rewse.jp` を閉じて fox に適用し、security-findings のペンテストを外す。外からは 403、自宅とオフィスからは使えることを確かめる。
6. IntelliTrend Mobile を廃止する。

## 確認すること

- 適用した各タグの 2 回目の実行が `changed=0` になる。check モードが失敗しない。
- `ss -ltnp` で adapter の待ち受けが `127.0.0.1:10054` と `127.0.0.1:10055` だけで、8081 は zabbix-mcp のままである。
- adapter のログに、Zabbix Bridge への登録とアクセストークンの取得の成功が出る。
- 利用者の iPhone に、障害と復旧の両方の通知が届く。
- CloudFront 経由（自宅の外、または `curl --resolve` で CloudFront のエッジを指定）で `https://zabbix.rewse.jp/zabbix/` と `/zabbix/api_jsonrpc.php` が 403 になる。自宅とオフィスからは Web 画面を使える。zabbix-mcp は今までどおり API を呼べる。
- pre-commit と pytest が通る。

## 構築側に任せること

- タスクの分け方、名前、テンプレートの細部、テストの書き方。
- EULA の同意コマンドの check モードでの扱い。
- 端末用ユーザー、ロール、グループの名前。
- Push のメッセージテンプレート。既定のままでよい。
