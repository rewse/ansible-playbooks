# container を Apple の署名付き pkg で入れる

## 目的

Mac の `container`（apple/container）を、Homebrew の formula から Apple が GitHub Releases で配る署名付き pkg に切り替える。

Homebrew 版では、認証が必要なレジストリへの push と pull が `error querying keychain for <host> (cause: "queryError("query failure: unhandledError(status: -25308)")")` で失敗する。`container registry login` は成功するが、キーチェーンから認証情報を読むのは `container` 本体ではなく `container-core-images` プラグインで、securityd はこの読み出しに確認ダイアログを要求する。ダイアログを出せないため `CSSMERR_CSP_NO_USER_INTERACTION` で拒否され、これが `-25308` になる。利用者のターミナルから実行しても、`container registry logout`、キーチェーンアクセスでの項目削除、`container system stop` と `start` の後でも同じだった。

Homebrew 版はソースからビルドしたアドホック署名（`Signature=adhoc`、Team ID なし）で、バイナリごとに別のアプリとして扱われる。apple/container#1310 でメンテナーが、Homebrew 版と release の pkg では別アプリに見えるため `-25xxx` が出ると説明している。release の pkg は `container` と `container-core-images` の両方が Developer ID（Team `UPBK2H6LZM`）で署名され、公証も通っている。

入れ替え後の確認（youth）では、署名付き版の `container-core-images` が最初に項目を読んだとき、securityd が確認ダイアログを出し（`displaying keychain prompt`）、許可された後は確認なしで読めた。Homebrew 版では、securityd が `code requirement check failed (-67050), client is not Apple-signed` を記録してダイアログを出せなかった。同じチームならダイアログなしで共有できる、という当初の見込みは外れたが、ダイアログを出せることで問題は解消した。

apple/container の README が案内するインストール方法も、GitHub Releases の署名付き pkg である。AGENTS.md の「ベンダーが案内する方法で入れる」にも合う。

## ゴール

- youth と 7cf34ded5d65（darwin ロールを使う Mac すべて）で、`command -v container` が `/usr/local/bin/container` を返し、そのバイナリが Team `UPBK2H6LZM` で署名されている。
- `container registry login public.ecr.aws` の後、`container image pull` と `container image push` がキーチェーンのエラーなしで通る。
- Homebrew の `container` formula が消えている。
- 新しいリリースは公開から `supply_chain_cooldown_days` 日たってから入る。
- 版が変わらない実行では become のパスワードを求めず、2回目の実行が `changed=0` になる。

## ゴールにしないこと

- キーチェーンの古い項目の自動削除。Homebrew 版が作った項目は一度だけ手で消す（後述）。
- `container system start` の自動起動（launchd への登録など）。今も必要なときに手で起動している。
- ローカルのイメージやコンテナの移行。必要なら作り直す。

## 制約

- pkg は `/usr/local` に入り、`installer` に root が要る。エージェントの shell には TTY がないので、版が変わる実行は利用者が `-K` を付けてターミナルで流す。
- README によると、更新や入れ直しの前に `container system stop` で止める必要がある。
- PATH では `/opt/homebrew/bin` が `/usr/local/bin` より前にあるので、Homebrew 版が残っている間はそちらが使われる。
- youth だけに、chezmoi（rewse/dotfiles）が置くラッパー `~/.local/bin/container` があり、PATH の先頭にある。`system start` のときだけ ExternalHD の `--app-root` を足し、ほかのサブコマンドは本物の CLI に渡す。本物のパスは `REAL_CONTAINER` に決め打ちしてあるので、Homebrew 版を消す前に `/usr/local/bin/container` に変える（rewse/dotfiles `41166a9`）。
- リリースのアセットは `container-<version>-installer-signed.pkg`、`container-installer-unsigned.pkg`、`container-dSYM.zip` で、checksum のファイルはない。GitHub API の asset `digest`（sha256）は `aged_release` が `checksum` として返す。1.7.1 で、この値とダウンロードしたファイルの sha256 が一致することを確かめた。
- pkg の識別子は `com.apple.container-installer`、PackageInfo の version はリリースのタグ（`1.7.1`）と同じ。

## 方式の検討

- A. Apple の署名付き pkg を `aged_release` で入れる（採用）。ベンダーが案内する方法で、署名が更新をまたいで変わらない。root が要るので、版が変わる実行は `-K` 付きになる。
- B. Homebrew 版のまま、キーチェーンの項目のアクセス制御に `container-core-images` を足す。すぐ直るが、formula のリビジョンが上がるたびにハッシュが変わってやり直しになり、apple/container#1733 では効かなかった報告もある。
- C. push だけ skopeo（`container image save` で書き出して `skopeo copy`）にする。キーチェーンを通らないが、`container` の認証付きの pull と push は壊れたまま残る。

利用者が A を選んだ。

## 設計

### `roles/darwin/vars/main.yml`

`darwin_packages` から `container` を外す。

### `roles/darwin/tasks/container.yml`（新規）

`tasks/main.yml` で import し、タグは `darwin_container` と `update`。置き場所は `package` の後（Homebrew 版を消すのに `community.general.homebrew` を使うため）。タスクの順は次のとおり。

1. `aged_release` で `github-release:apple/container`、asset `container-{version}-installer-signed.pkg` を解決する。
2. `get_url` で `~/Library/Caches/` に版付きの名前で置き、`checksum` に lookup の値を渡す。
3. `pkgutil --pkg-info com.apple.container-installer` で入っている版を調べる（`changed_when: false`、`failed_when: false`、`check_mode: false`）。入っていなければ rc が 0 以外になる。
4. 入っている版が解決した版と違うときだけ、次を行う。
   - `container system status` で動いているかを調べ、動いていれば `container system stop` で止める。
   - `installer -pkg <pkg> -target /` を `become: true` で実行する。その前に、become が使えるかを `ping` で確かめる。`-K` なしの実行が、サービスを止めた後で失敗しないようにするため。
   - 起動し直しはしない。止めたときは、`container system start` で起動するよう `debug` で知らせる。youth では chezmoi のラッパー `~/.local/bin/container` が `system start` に ExternalHD の `--app-root` を足すので、playbook が `/usr/local/bin/container` を直接呼ぶと既定の場所で起動してしまう。
5. Homebrew の `container` を `community.general.homebrew` の `state: absent` で消す（古い状態の削除なので最後に置く）。全 Mac で消えたらこのタスクは削除する。

check mode では pkg をダウンロードしないので、停止とインストールを飛ばし、その旨を `debug` で出す（`security.yml` と同じ形）。

`command` を使うタスクには、モジュールがない理由をコメントで書き、`changed_when` を付ける。

### テスト

`tests/test_darwin_container.py` に、`tests/test_darwin_sshd.py` と同じ形の契約テストを置く。

- `darwin_packages` に `container` がない。
- lookup が `github-release:apple/container` と署名付き pkg のアセット名を使う。
- `get_url` が `checksum` を渡す。
- `installer` のタスクが `become: true` で、版が違うときと check mode でないときだけ動く。
- Homebrew の `container` を `state: absent` で消すタスクがある。
- `tasks/main.yml` が `container.yml` をタグ `darwin_container` と `update` で import する。

### 一度だけの手作業

適用の後、利用者が各 Mac で次を行う。

1. キーチェーンアクセスで `public.ecr.aws` を検索し、Homebrew 版が作った項目を消す。
2. `aws --profile rewse-blog-deploy --region us-east-1 ecr-public get-login-password | container registry login --username AWS --password-stdin public.ecr.aws` でログインし直す。

### 適用と確認

1. youth で chezmoi のラッパーの変更を `chezmoi apply` してから、`ansible-playbook darwin-personal.yml --tags darwin_package,darwin_container -K` を利用者がターミナルで流す。止めたと表示されたら、`container system start` で起動する。
2. `command -v container` が `/usr/local/bin/container`、`codesign -dv` が `TeamIdentifier=UPBK2H6LZM` を示し、`brew list --formula` に `container` がない。
3. 手作業の後、`container image pull --platform linux/amd64 public.ecr.aws/v5r5z4u0/amplify-hugo-vips:v10` がキーチェーンのエラーなしで通る。読み出しの確認には、公開レジストリへ書き込まない pull を使う。
4. 同じ playbook の2回目が `-K` なしで `changed=0` になる。
5. 7cf34ded5d65 は `darwin-business.yml` で同じ手順を利用者が流す。

pull が同じエラーで失敗したら、この設計の前提（署名付き版ならキーチェーンを共有できる）が崩れている。そのときは `/usr/local/bin/uninstall-container.sh -k` で外し、コミットを revert して Homebrew 版に戻し、方式を考え直す。

## 実装者に任せること

- `container system status` の結果から「動いている」を判定する方法（rc か出力か）。
- 版の比較に使う `pkgutil` の出力の読み方。
- 古い pkg を `~/Library/Caches/` から消すか（`hugo.yml` は古いアーカイブを消している）。
- 契約テストの細かな項目。
