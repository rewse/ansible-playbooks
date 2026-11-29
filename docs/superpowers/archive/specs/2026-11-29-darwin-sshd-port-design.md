# 個人用 Mac の SSH を 31022 番でインターネットに公開する

## 目的

iPhone と iPad の Rex から、家の外でも個人用 Mac（youth）に SSH でつなぎたい。そのために、`2026-11-29-darwin-sshd-design.md` で外せた「外から Mac に届く経路」を作る。ポートは 22 番をやめて 31022 番にする。fox（11022）や hotel（21022）と同じく、家の中でも外でも同じ番号を使う。こうすれば、iPhone や iPad の接続先は、どこからでも `youth.rewse.jp:31022` のひとつで済む。

## ゴール

- `darwin-personal.yml` の実行で、youth が 31022 番で SSH を受け付けるようになる。
- 22 番では SSH を受け付けない。
- 家の LAN、Teleport の VPN、インターネットのどこからでも、`youth.rewse.jp:31022` に IPv4 と IPv6 でつながる。
- 2 回目の実行は `changed=0` になり、変更がないときに become のパスワードを求めない。

## ゴールにしないこと

- Wi-Fi だけでつないでいるときに、外からつながること。外から届くのは、有線（en0）をつないでいるときだけでよい。
- youth が家の外にあるときに、つながること。
- Mac で fail2ban のような締め出しをすること。鍵認証だけにしているので、それで足りるとする。
- 会社の Mac（`darwin_business`）への適用。
- UDM のポート転送とファイアウォールポリシー、au のホームゲートウェイ、Route 53 を Ansible で管理すること。fox と hotel の SSH の分も手で作っているので、それにそろえる。

## 失敗とみなすこと

- 22 番で SSH が受け付けられたままになっている。
- 31022 番で、パスワードやキーボード対話式のログインができる。
- 会社の Mac に LaunchDaemon が入る。

## 制約

- macOS の sshd は、launchd の `com.openssh.sshd`（`/System/Library/LaunchDaemons/ssh.plist`）がソケットを持ち、接続ごとに `/usr/libexec/sshd-keygen-wrapper` を起動する。ソケットは `SockServiceName = ssh` で 22 番に固定されている。`sshd_config` の `Port` はソケットを開かないので効かない。また、この plist は SIP で守られていて書き換えられない。
- 別の番号で受けるには、`/Library/LaunchDaemons` に自作の plist を置き、同じプログラムを別のソケットで起動するしかない。sshd の設定ファイルは共通なので、`000-key-only.conf` はこちらにも効く。
- 自作の LaunchDaemon は、システム設定のリモートログインのスイッチとは関係なく動く。22 番を閉じるには、リモートログインを手でオフにする。オフにしても、自作のデーモンは止まらない。
- `/Library/LaunchDaemons` への書き込みと、launchd への読み込みには root が要る。既存の `sshd` コンポーネントと同じく、先に状態を比べて、違うときだけ become する。
- youth の LAN のアドレスは、有線（en0）と Wi-Fi（en1）の 2 つある。家の中で `youth.rewse.jp` を引くと、UDM が有線のアドレスを返す。公開ゾーンの Route 53 には、まだ `youth.rewse.jp` のレコードがない。
- macOS の IPv6 には一時アドレス（`temporary`）と安定アドレス（`secured`、RFC 7217）がある。安定アドレスは、プレフィックスとインターフェースが同じなら変わらない。外から受ける接続には、有線の安定アドレスを使う。au にプレフィックスを変えられると、この値は変わる。この点は fox や hotel と同じである。
- 家に IPv6 で入ってくる接続は、au のホームゲートウェイの「IPv6 ホスト公開設定」と、UDM のファイアウォールポリシーの両方で通す必要がある。

## 方式の比較

- A. Mac は 22 番のままにして、UDM で「WAN 31022 → youth:22」に転送する。Mac 側の変更がなく、リモートログインのスイッチで止められる。ただし、家の中では `youth.rewse.jp` が LAN のアドレスに解決されるので、接続先が家の中では 22 番、外では 31022 番に分かれる。iPhone の接続先をひとつにできないので、採らない。
- B. Mac が自作の LaunchDaemon で 31022 番を受け、UDM は同じ番号で転送する。どこからでも同じ名前と同じ番号でつながる。fox や hotel と同じ形になる。これを選んだ。

## 決まっている設計

- darwin ロールの `sshd` コンポーネントに、LaunchDaemon の plist を置くタスクと、launchd に読み込ませるタスクを足す。plist は Apple の `ssh.plist` と同じプログラムを起動し、ソケットだけを `darwin_sshd_port` の番号にする。Bonjour での告知はしない。
- ポートはインベントリ変数 `darwin_sshd_port` で持ち、`inventory/group_vars/darwin_personal/darwin.yml` に `31022` を書く。この変数がないホストには plist を置かない。変数を消したホストに plist が残っていれば、launchd から外して消す。
- リモートログインは、システム設定から手でオフにする。
- UDM には次を手で作る。
  - 有線の MAC アドレスに今の LAN アドレスを固定する DHCP の予約
  - ポート転送「youth: SSH」（WAN 31022 → 有線の LAN アドレス:31022、送信元の制限なし）
  - IPv6 を通すファイアウォールポリシー「PortForward Allow [Youth: SSH]」（fox や hotel と同じ形のもの）
- au のホームゲートウェイの「IPv6 ホスト公開設定」に、有線の安定アドレスの 31022 番を足す。
- Route 53 の公開ゾーンに、`youth.rewse.jp` の A（fox と同じ WAN のアドレス）と AAAA（有線の安定アドレス）を足す。
- iPhone と iPad の Rex の接続先を、`youth.rewse.jp:31022` に変える。

## 実装者に任せること

- plist のラベル名とファイル名。
- launchd への読み込みに `community.general.launchd` を使うか、`launchctl bootstrap` を `command` で呼ぶか。
- 「変更がないときは become しない」の実現方法。
- テストの範囲。少なくとも次を固定する。
  - plist のソケットが `darwin_sshd_port` を使うこと
  - 22 番（`ssh`）を使わないこと
  - 変数がないホストではタスクが飛ぶこと
- 適用後の確認方法。たとえば次のようなもの。
  - `nc -z` で 31022 番が開き、22 番が閉じていることを見る
  - パスワード認証だけを指定した `ssh -p 31022` が拒否されることを見る
  - alfa から IPv4 と IPv6 でつながることを見る
- UDM、Route 53、ホームゲートウェイの作業を、エージェントが API でやるか、ユーザーが手でやるかの切り分け。どれも外部への書き込みなので、作業の前に確認を取る。
