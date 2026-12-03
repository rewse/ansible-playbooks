# SSH の鍵交換を耐量子のハイブリッドにそろえる

## 目的

2026 年 12 月の NSA の勧告は、棚卸しで印を付ける対象に「P-384 と P-521 以外の楕円曲線」を挙げた。P-256 と X25519 が思ったより弱い可能性がある。鍵交換が破られると、記録された通信が後から解読される。

調べると、自宅の SSH の鍵交換は PQ ハイブリッドを使えるのに使っていなかった。

- Mac から出る接続（fox、hotel、alfa、sierra、GitHub）はすべて `ecdh-sha2-nistp256` になる。macOS の `/etc/ssh/crypto/apple.conf` が `KexAlgorithms ^ecdh-sha2-nistp256` で P-256 を先頭に足すためである。SSH ではクライアントの並びの先頭から選ばれる。
- fox と hotel から出る接続は、raspberrypi ロールの `/etc/ssh/ssh_config.d/kex_algorithms.conf`（`KexAlgorithms=ecdh-sha2-nistp521`）で P-521 に固定されている。hotel の root が fox に入る同期やフェイルオーバーもこれを使う。

## ゴール

- Mac（youth と corporate Mac）から出る SSH は、`mlkem768x25519-sha256` か `sntrup761x25519-sha512`（`@openssh.com` 付きを含む）だけを使う。例外は corporate Mac から `git.amazon.com` への接続で、PQ ハイブリッドを持たないので `ecdh-sha2-nistp521` と `ecdh-sha2-nistp384` を後ろに残す（rewse/dotfiles#52 で確かめた）。
- fox と hotel から出る SSH は、`sntrup761x25519-sha512@openssh.com` だけを使う。
- 上の変更のあとも、今ある経路（Mac から各ホストと GitHub、ホスト間、hotel の自動処理、Ansible）がすべて動く。

## 対象外

- サーバー側（各ホストの sshd）で PQ ではない鍵交換を断ること。iPhone と iPad の Rex、htch-runtime の Muse が PQ に対応しているかを確かめてから、別の作業として扱う。
- ログイン鍵とホスト鍵の入れ替え（RSA へのつなぎ、ML-DSA）。次の作業として別に spec を書く。
- alfa から出る接続。Ubuntu 24.04 の既定の並びは `sntrup761x25519-sha512@openssh.com` が先頭で、上書きもない。
- sierra から出る接続。

## 避けたいこと

- PQ に対応していない相手に、Mac や fox・hotel から繋がらなくなること。今わかっている相手はすべて対応している。fox・hotel・alfa の OpenSSH 9.6 は `sntrup761x25519-sha512@openssh.com`、sierra の 10.0 と GitHub は両方に対応している（GitHub は手元で両方を指定して確かめた）。
- 知らない名前を書いて ssh が起動しなくなること。OpenSSH 9.6 は `mlkem768x25519-sha256` を知らないので、Linux の設定には書かない。

## 考えた方法

- A. 許す鍵交換を PQ ハイブリッドだけに絞る。PQ でない相手とは繋がらなくなるが、気づかないまま古い方式に落ちることはない。
- B. 並びの先頭に PQ ハイブリッドを足す（`^` を使う）。PQ でない相手にも繋がるが、相手が古いと黙って古い方式を使う。
- C. raspberrypi の上書きを消して既定の並びに戻す。fox・hotel では B と同じになり、Mac は直らない。

A を選んだ。繋ぐ相手は決まっていて、すべて PQ に対応している。新しい相手が対応していなければ、繋がらないことで気づける。

## 決めたこと

- chezmoi の `private_dot_ssh/config.tmpl`: darwin の `Host *` に `KexAlgorithms mlkem768x25519-sha256,sntrup761x25519-sha512,sntrup761x25519-sha512@openssh.com` を置く。OpenSSH 9.9 より前（fox・hotel・alfa の 9.6）は sntrup761 を `@openssh.com` の名前でしか知らない。corporate Mac（7cf34ded5d65）では、その前に `Host git.amazon.com` を置いて上の並びに P-521 と P-384 を足す。`~/.ssh/config` は `/etc/ssh/ssh_config` より先に読まれ、ssh は最初に得た値を使うので、Apple の設定より優先される。
- ansible-playbooks の `roles/raspberrypi/files/kex_algorithms.conf`: `KexAlgorithms sntrup761x25519-sha512@openssh.com` にする。
- それぞれにテストを足す。chezmoi は `ssh -G` で、darwin のどのホストでも鍵交換が PQ ハイブリッドだけになり、Linux の描画では変わらないことを確かめる。

## 作る人に任せること

- テストの書き方。
- 変更後の確認の手順。`ssh -v` の `kex: algorithm:` の行で、実際に使われた方式を見る。
