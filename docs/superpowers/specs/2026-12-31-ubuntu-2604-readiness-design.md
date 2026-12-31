# Ubuntu 26.04 LTS へのアップグレードに備える

## 目的

Ubuntu ホストを 24.04 LTS から 26.04 LTS へ `do-release-upgrade` で上げた直後に、同じ playbook が 24.04 と 26.04 の両方で check と apply を終了コード 0 で終えるようにする。アップグレード直後の Ansible 実行で、外部 APT source、PHP の設定、kernel command line を 26.04 向けに戻す。

## ゴール

- 24.04 のホストで、変更後の playbook の check と apply が今と同じ結果になる。
- 26.04 へ上げたホストで、Ansible を一度適用すると次の状態になる。
  - Zabbix と MySQL の APT source が `resolute` を指し、有効になっている。
  - PHP 8.5 に timezone、upload-progress、`pcre.jit=0` の設定が入っている。
  - NVMe の省電力無効化と、MH-Z19 用のシリアルコンソール除去が、A/B ブートの kernel command line に残っている。
- Raspberry Pi ホストの時刻同期が Chrony になり、`ntp.nict.jp` と `ntp.jst.mfeed.ad.jp` を使う。

## 非ゴール

- OS のアップグレード自体を Ansible で行うこと。
- Postfix の chroot 無効化。postfix_client ロールは `master.cf` を管理しておらず、`postfix chroot` は 26.04 にしかないので、アップグレード後に一度だけ手で行う。
- mod-php から php-fpm への移行。
- cloud_workstation の時刻同期。EC2 標準の Chrony のまま使う。

## 制約

- 26.04 の Apache unit は `MemoryDenyWriteExecute=yes` を持ち、mod-php の PCRE JIT が `Allocation of JIT memory failed` で失敗する（LP: #2144455）。
- `do-release-upgrade` は外部 APT source を無効化する。`zabbix-release` の source ファイルは conffile で、`apt` モジュールの既定の `force-confold` では無効化された内容が残る。
- `mysql-apt-config` は source のコードネームを debconf の `mysql-apt-config/repo-codename` に保存し、再構成時もその値を使う。
- 26.04 の flash-kernel（pi-try）は初回にブートパーティションを移行し、ルートの `cmdline.txt` を `current/` へ移して消す。以後は flash-kernel が実行のたびに `current/cmdline.txt` を `new/cmdline.txt` へコピーする。`config.txt` はルートに残る。
- 24.04 で `chrony` を入れると `systemd-timesyncd` は削除される。

## アプローチ

| 項目 | 案 | 判断 |
|---|---|---|
| PCRE JIT | PHP の `pcre.jit=0` | 採用。Apache の hardening を残せる。opcache JIT はもともと無効 |
| PCRE JIT | unit を上書きして `MemoryDenyWriteExecute=no` | 不採用。hardening を外すことになる |
| PCRE JIT | php-fpm へ移行 | 不採用。Zabbix の vhost が mod-php の挙動（`AcceptPathInfo`）に依存しており、変更が大きい |
| PHP のバージョン | `vars/ubuntu.yml` にリリースのコードネームから版を引く対応表を置く | 採用。値は OS で決まる定数で、`vars/<distribution>.yml` の役割に合う |
| PHP のバージョン | 実行時に `phpquery` などで調べる | 不採用。`command` と `set_fact` が増える |
| Zabbix source | `zabbix-release` の導入だけ `force-confnew` にする | 採用。source ファイルはパッケージが丸ごと所有しており、ローカルの変更はない |
| Zabbix source | source を `deb822_repository` で自前管理する | 不採用。Zabbix が案内する導入方法から外れる |
| MySQL source | debconf の値を合わせ、変わったときだけ `dpkg-reconfigure` | 採用。パッケージの仕組みのまま source を書き直せる |
| cmdline.txt | `current/` と `new/` にあるものを編集し、どちらもなければルートを編集する | 採用。未試行の `new/` があっても変更が失われない |
| cmdline.txt | 24.04 ではルート、26.04 では `current/` とリリースで分ける | 不採用。移行の有無はリリースではなくブートパーティションの状態で決まる |
| 時刻同期 | 24.04 のうちに Chrony へ移す | 採用。アップグレード後の手作業が減り、24.04 でも動く |

## 設計

### httpd

- `vars/ubuntu.yml` の `httpd_php_version` を、`ansible_facts['distribution_release']` をキーにした対応表（`noble: "8.3"`、`resolute: "8.5"`）から引く。対応表にないリリースでは失敗させる。
- `files/pcre-jit.ini` を追加し、timezone と同じ形で `mods-available` へ置いて `phpenmod` する。変更時は `Restart Apache`。

### zabbix_agent、zabbix_server、zabbix_bridge_adapter

- `package | Install zabbix-release package` に `dpkg_options: force-confnew,force-confdef` を付ける。

### database_client

- `mysql-apt-config` の導入後に、debconf の `mysql-apt-config/repo-codename`（`select`）を `ansible_facts['distribution_release']` に合わせる。
- 値が変わったときだけ `dpkg-reconfigure -f noninteractive mysql-apt-config` を実行し、パッケージ一覧を更新する。

### raspberrypi の nvme、mhz19 の serial

- `/boot/firmware/current` と `/boot/firmware/new` の `cmdline.txt` を探し、見つかったものすべてを編集する。どちらもなければ `/boot/firmware/cmdline.txt` を編集する。編集内容（正規表現と置換）は今のまま。

### raspberrypi の ntp

- `chrony` を入れ、`/etc/chrony/sources.d/` に NTP サーバー 2 台の source ファイルを template で置く。Ubuntu 標準の `ubuntu-ntp-pools.sources` は変更しない。
- source ファイルが変わったときだけ Chrony を再起動する。
- `timesyncd.conf` を編集するタスクと `Restart systemd-timesyncd` handler を削除する。`systemd-timesyncd` は `chrony` の導入で削除される。

## 検証

- pytest の静的テストで、上記の各タスクの形（対象パス、`dpkg_options`、対応表、source ファイルの内容）を確かめる。
- pre-commit を通す。
- 24.04 の各ホストで、変更したロールとコンポーネントに `--tags` を絞った check と apply を行う。
- 26.04 での動作は、アップグレードした最初の Raspberry Pi ホストで apply して確かめる。

## ビルダーに任せること

- source ファイル名、テスト名、タスク名の細部。
