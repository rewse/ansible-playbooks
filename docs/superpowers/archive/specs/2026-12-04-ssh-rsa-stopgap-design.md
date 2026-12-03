# SSH の鍵を、つなぎとして RSA-4096 にそろえる

## 目的

2026 年 12 月の NSA の勧告は、棚卸しで印を付ける対象に「P-384 と P-521 以外の楕円曲線、EdDSA」を挙げ、RSA は挙げなかった。Filippo Valsorda はこれを、256 ビットの楕円曲線（P-256、Ed25519）が破られたか大きく弱まった、という意味に読んでいる。この読みが正しければ、楕円曲線の公開鍵から秘密鍵を計算され、なりすましてログインされるおそれがある。

本来の移行先は ML-DSA（OpenSSH 10.6 の `ssh-mldsa44-ed25519`）である。しかし fox・hotel・alfa の Ubuntu 24.04 は OpenSSH 9.6 で、1Password のエージェントも ML-DSA に対応していない。そこで、勧告と Valsorda がつなぎとして挙げる RSA に、こちらで替えられる鍵をそろえる。

鍵交換はすでに PQ ハイブリッドにしてある（`docs/superpowers/archive/specs/2026-12-03-ssh-pq-kex-design.md`）。今回はログインの鍵とホスト鍵を扱う。

## ゴール

- 次の鍵を RSA-4096 の鍵に替え、古い Ed25519 の鍵をすべての登録先から外す。
  - 個人の鍵（1Password の `id_ed25519`）
  - hotel の root が fox に入る鍵（`/root/.ssh/id_ed25519_primary`）
  - fox で stock-price-fetcher を読む deploy key（`/root/.ssh/id_ed25519_stock_price_fetcher`）
  - Muse が fox と hotel の `muse` アカウントに入る鍵（`/home/hatch/.ssh/id_ed25519`）
- Mac と fox・hotel・alfa、htch-runtime の ssh が、相手のホスト鍵として RSA を使う。
- 入れ替えのあとも、今ある経路がすべて動く。Mac から各ホストと GitHub、ホスト間（転送したエージェント）、hotel の自動処理、stock-price-fetcher の checkout、iPhone からの Rex、Muse から fox と hotel、Ansible の接続。

## 対象外

- iPhone と iPad の Rex の鍵（`rex@atom`、`rex@chemical`、ECDSA P-256）。Rex for iOS は Secure Enclave で鍵を作り、P-256 しか選べない。iPhone から入るのは大事な使い方なので、Rex が RSA か ML-DSA に対応するまでこのまま使う。
- サーバー側で RSA 以外の鍵を断ること。Rex の P-256 鍵を受け付け続ける必要がある。
- サーバーのホスト鍵の作り直しや、Ed25519・ECDSA のホスト鍵をやめること。Rex は今のホスト鍵を覚えており、外すと Rex からつながらなくなる。
- ML-DSA への移行。OpenSSH 10.6 と 1Password の対応を待つ。
- corporate Mac の社内ホストのホスト鍵。社内ホストが RSA のホスト鍵を持っているかを確かめていない。

## 避けたいこと

- 移行の途中で fox、hotel、alfa、sierra、youth に入れなくなること。前回と同じく、新しい鍵を足して動くのを確かめてから古い鍵を外し、作業中は既存のセッションを 1 本開いておく。
- hotel の自動処理が fox に入れなくなること。とくに `homeassistant-failover` は、fox に SSH できないと fox を「届かない」と判断する。新しい鍵で動くのを確かめるまで、古い鍵を fox から外さない。
- ホスト鍵の種類を RSA に絞った時点で、known_hosts に RSA の鍵がなく、`BatchMode=yes` の接続（hotel の自動処理、Ansible、ホスト間）が「ホストを確かめられない」で止まること。絞る前に、各 known_hosts に RSA のホスト鍵が入っていることを確かめる。
- 前回の RSA-2048 の鍵を戻すこと。秘密鍵の中身が作業セッションの出力に出たので、使わない。

## 制約

- 1Password の SSH Key アイテムが作れるのは Ed25519 と、2048・3072・4096 ビットの RSA である。エージェントもこの 2 種類しか扱わない。
- fox・hotel・alfa のホスト鍵は RSA-3072、sierra は RSA-2048。どれもすでにある。
- macOS の `/etc/ssh/crypto.conf` は `HostKeyAlgorithms` を指定していない。ssh は最初に得た値を使うので、`~/.ssh/config` の値が優先される。
- chezmoi と ansible-playbooks のリポジトリは公開されている。1Password のアイテム ID をコミットメッセージに書かない。
- htch-runtime の中は直接見られない。Muse の鍵はユーザーが Muse に頼んで作ってもらう。
- 古い Ed25519 の秘密鍵は 1Password の中とホストの root の下にある。外に出たことはない。

## 考えた方法

- A. こちらで替えられる鍵を今すぐ RSA-4096 にし、ホスト鍵は RSA を優先させる。ML-DSA に移れるようになったらもう一度替える。
- B. ML-DSA を待つ。手間は一番少ないが、Ubuntu 24.04 に OpenSSH 10.6 が来る見込みはなく、1Password の対応時期もわからない。そのあいだ疑わしい鍵を使い続ける。
- C. Ed25519 と RSA を両方置く。攻撃する側は弱い方を使えばよいので、守りは強くならない。

A を選んだ。

## 決めたこと

### 鍵

- 個人の鍵: 1Password の `chezmoi` 金庫に、RSA-4096 の SSH Key アイテム `tats@1password` を作る。`agent.toml` の向き先をこれに替える。1Password が出す公開鍵にはコメントが付かないので、`authorized_keys` に書くときのコメントと GitHub の鍵のタイトルも `tats@1password` にそろえる。誰の鍵で、秘密鍵がどこにあるかが名前で分かる。`user@host` の形は特定のマシンの鍵に見え、メールアドレスは公開リポジトリの inventory に載るので使わない。
- hotel の root の鍵と deploy key: `community.crypto.openssh_keypair` で `type: rsa`、`size: 4096` の鍵を新しいパス（`/root/.ssh/id_rsa_primary`、`/root/.ssh/id_rsa_stock_price_fetcher`）に作る。fox 側の `from="192.168.0.40",restrict` はそのまま残す。古い Ed25519 の鍵ファイルは、新しい鍵で動くのを確かめたあとで消す。
- Muse の鍵: ユーザーが Muse に、htch-runtime で RSA-4096 の鍵を作って公開鍵を渡すよう頼む。その公開鍵を `muse_ssh_public_key`（`roles/muse/vars/main.yml`）に入れ、chezmoi の htch-runtime 用の `IdentityFile`（`fox`、`hotel`、`github.com` の 3 か所）を新しい鍵に替える。Muse の鍵は GitHub には登録されていないので、GitHub での作業はない（ユーザーに確認済み）。

### ホスト鍵

- Mac: chezmoi の `private_dot_ssh/config.tmpl` の darwin の `Host *` に、youth などでは `HostKeyAlgorithms rsa-sha2-512,rsa-sha2-256` を置く。corporate Mac では、自分のホスト（fox、hotel、alfa、sierra、youth）と github.com の `Host` ブロックだけに同じ値を置き、社内ホストは既定のままにする。`HostKeyAlgorithms` を指定すると `^` でも、相手が RSA のホスト鍵を持っていれば ssh は RSA を選ぶ。known_hosts に別の種類しかない社内ホストでは確認で止まるので、社内ホストには指定しない（最終レビューの指摘で変えた）。
- fox・hotel・alfa: ubuntu ロールの `ssh` コンポーネントで、`/etc/ssh/ssh_config.d/` に `HostKeyAlgorithms rsa-sha2-512,rsa-sha2-256` を置く。
- htch-runtime（Muse）: chezmoi の htch-runtime 用の分岐に `HostKeyAlgorithms rsa-sha2-512,rsa-sha2-256` を置く。この分岐の Host ブロックは共通のブロックより前にあり、ssh は最初に得た値を使うので、値が共通の設定に負けない位置に置く（ユーザーの判断）。
- 絞る前に、Mac の tats、fox・hotel・alfa の tats と root、htch-runtime の `/home/hatch/.ssh/known_hosts` に、つなぐ相手の RSA のホスト鍵を入れる。htch-runtime の分は、ユーザーが Muse に取り込みと確認を頼む。

### 登録先

| 登録先 | 足すもの | 外すもの |
|---|---|---|
| GitHub（認証用） | 個人の RSA 鍵 | `id_ed25519` |
| GitHub の stock-price-fetcher の Deploy keys | 新しい deploy key（読み取り専用） | Ed25519 の deploy key |
| fox・hotel・alfa の ubuntu | 個人の RSA 鍵 | `id_ed25519` の行 |
| fox・hotel・alfa の tats | ubuntu ロールで反映。fox には hotel の root の新しい鍵も inventory で足す | 同じ |
| fox・hotel の muse | `muse_ssh_public_key` を替えて muse ロールで反映（`exclusive: true` なので古い鍵は消える） | 同左 |
| sierra の root | 個人の RSA 鍵 | `id_ed25519` の行 |
| youth の tats | `darwin_sshd_authorized_keys` を替えて `darwin_sshd` タグで反映 | `id_ed25519` の行を手で消す |

## 確かめること

- 1Password のエージェントが RSA-4096 の鍵で `rsa-sha2-512` の署名を返すこと。
- 転送したエージェントの RSA 鍵で、fox・hotel・alfa から GitHub と残りのホストに入れること。
- ホスト鍵を RSA に絞ったあと、`ssh -v` の `Server host key: ssh-rsa` で、実際に RSA が使われていること。

## 作る人に任せること

- テストの書き方と、作業の順番。ただし、新しい鍵を足して確かめる前に古い鍵を外さない。known_hosts に RSA のホスト鍵が入ったことを確かめる前に、ホスト鍵の種類を絞らない。
- known_hosts に RSA のホスト鍵を入れる方法（`UpdateHostKeys` で覚えさせる、`ssh-keyscan` を家の中から取る、など）。
- ubuntu ロールに置くファイルの名前と、変数を使うかどうか。
- Muse に渡す依頼の文面。貼り付けてそのまま使える形にする。
