# サプライチェーンのクールダウンの緊急例外

## 目的

依存のクールダウン（公開から 96 時間、4 日）は、乗っ取られたリリースを掴まないための待ち時間である。一方、ベンダーが「今すぐ更新せよ」と告知するセキュリティリリースでは、待つことのほうが危険になる。2026-12-09 の Node.js セキュリティリリース（26.15.0、24.24.0、22.24.0）が発端で、公式アカウントは当日中の更新を求めている。

このため、公式の告知という証拠があるときに限ってクールダウンを外せるようにする。あわせて、Pullfrog の Dependabot レビューにクールダウンの確認を加える。Dependabot のセキュリティ更新はクールダウンを無視して PR を開くので、npm 以外は公開直後のリリースがそのまま承認されうる。

## ゴール

- 公式の即時更新の告知を証拠に、クールダウン前のリリースを採用してよいというルールを一か所に定める。
- Pullfrog が Dependabot PR のリリース経過時間を確かめ、96 時間未満なら証拠がない限り承認しない。
- ansible-playbooks の `aged_release` で、特定のソースの特定のバージョンだけをクールダウンの対象から外せる。
- Node.js を各ホストで修正版に上げる。

## 非ゴール

- private リポジトリの `dependabot-review` への同じ確認の追加。同じ穴はあるが今回は扱わない。
- npm と uv のクールダウン（`supply_chain_cooldown_environment`、chezmoi の npmrc と uv.toml、Safe Chain）への例外。今回の Node.js 更新では止まらない。
- 経過時間が 96 時間を過ぎた PR を Pullfrog に自動で再レビューさせる仕組み。

## アンチゴール

- 例外が「急いでいるから」で使われること。証拠は告知元のベンダー自身の発信に限り、第三者の記事や SNS の転載は認めない。
- 例外が修正版以外に広がること。後続のリリースや同じソースの別バージョンは通常どおりクールダウンにかかる。
- 例外の消し忘れで、クールダウンが外れたまま残ること。

## 制約

- X の投稿はログインなしでは取得できないことが多い。証拠には nodejs.org のブログや GitHub Security Advisory のような、そのまま取得できる URL を優先する。
- Pullfrog のエージェント（OpenCode と Codex のハーネス）は最初から webfetch と web search を使える。`pf config keys` にツールを足す設定項目はないので、変えるのはレビュー指示だけである。
- npm の依存は CI の Safe Chain（`SAFE_CHAIN_MINIMUM_PACKAGE_AGE_HOURS: 96`）が 96 時間未満のパッケージを止める。Pullfrog が承認しても CI が赤なら自動マージされない。
- public リポジトリの AGENTS.md は、メンテナのローカルファイル（common-standards など）を参照してはいけない。
- ansible-playbooks の AGENTS.md は、`inventory/group_vars/all/site.yml` に接頭辞なしで置く共有値を列挙している。

## 現状の Node.js

| 場所 | 入れ方 | クールダウン |
| --- | --- | --- |
| continuum-github の `report` アクション | `setup-node` の `node-version: 24` | なし（実行時に最新版を取る） |
| drivelens のビルドイメージ | `aged_release` で `oci:docker.io/library/node`、`^24\.\d+\.\d+-bookworm-slim$` | 4 日 |
| Mac | Homebrew（今は 26.13.1、stable は 26.15.0） | なし |
| Ubuntu | NodeSource の apt（LTS の 24 系） | なし |

止まるのは drivelens だけである。`24.24.0-bookworm-slim` は Docker Hub に 2026-12-09 17:51 UTC に push されている。

## アプローチ

### 例外ルールの置き場所

- A（採用）: chezmoi の common-standards にルールを一つ書く。各リポジトリの AGENTS.md から、人が判断するクールダウンの文は消す。
- B: クールダウンを書いている 7 つの AGENTS.md すべてに例外を書き足す。どこを見ても分かるが、同じ文が 7 か所に散らばり、ずれていく。

ユーザーが A を選んだ。AGENTS.md の文も消してよいとした。

### Pullfrog

レビュー指示に経過時間の確認と例外の条件を加える。ほかに筋の良い方法はなく、ユーザーも合意した。

### drivelens のクールダウンの外し方

- A: lookup に `days=0` と証拠のコメントを入れ、4 日後に戻すコミットを別に作る。単純だが戻し忘れる。
- B（採用）: inventory に例外のリストを置き、`aged_release` がそこに載ったバージョンだけをクールダウンなしで採用する。osv-scanner の `effectiveUntil` と同じ考えで、例外は期限が来ると効かなくなる。lookup の Python とテストに手が入る。

ユーザーが B を選んだ。

## 設計

### 1. common-standards のルール（chezmoi）

`dot_agents/rules/common-standards.md.tmpl` に、依存のクールダウンの節を新しく置く。中身は次のとおり。

- 第三者のリリースは、公開から 96 時間経つまで採用しない。リポジトリやツールがもっと長い値を強制しているなら、その値に従う。
- 例外として、ベンダーが公式に修正版への即時更新を求めているときは、96 時間を待たずにその修正版を採用してよい。公式とは、ベンダー自身のセキュリティアドバイザリ、リリースノート、ブログ、ベンダーの公式アカウントの投稿を指す。即時更新を求めるとは、"update now" や "upgrade immediately" のように更新を急ぐよう明示していることで、「X で修正」とだけ書いたアドバイザリは数えない。
- 例外は、告知が名指しした修正版だけに使う。証拠の URL を、採用するコミットか PR の本文に書く。
- 証拠はユーザーが示してもよいし、エージェントが見つけてもよい。エージェントが見つけたときは、採用する前にユーザーへ見せる。

最後の項目は、ユーザーとの会話で決めた。

github-config スキルの「Pullfrog のレビューが唯一のチェック」という記述（`dot_agents/skills/github-config/SKILL.md` の 17 行目付近）に、Pullfrog が経過時間も確かめることを書き足す。

### 2. 各リポジトリの AGENTS.md

人が判断するクールダウンの文（「96 時間未満のバージョンを避ける」など）は消す。ツールの設定を守らせる文は、リポジトリ固有の事実なので残す。たとえば「`SAFE_CHAIN_MINIMUM_PACKAGE_AGE_HOURS: 96` を保つ」「`[tool.uv] exclude-newer` を保つ」「Hex の `cooldown: "4d"` を保つ」がこれにあたる。どこまで消すかは自分の判断で、残す文はリポジトリの設定を変えさせないためにある。

| リポジトリ | 消す | 残す |
| --- | --- | --- |
| actions | 無し。`Install uv` の `version` を手で上げる手順だけは「96 時間以上前のリリースに」を消し、Dependabot が上げないことを残す | 手順 |
| enecoq-data-fetcher | 「96 時間以上前で、保守されていて」の手動確認 | `exclude-newer` を保つこと、ビルド制約、Safe Chain、OSV-Scanner |
| gnucash-quick-expense | 「96 時間以上前で」の要件 | `exclude-newer` を保つこと、`uv lock` の手順、OSV-Scanner |
| teslamate | 7 行目の採用禁止と「ユーザーが明示的に頼まない限り」 | 表（各エコシステムの設定の場所）と 14 行目の手順。14 行目の「クールダウンを満たすか確かめる」は残す |
| textlint-config-rewse | 29 行目の「96 時間未満のバージョンを避け」 | 27 行目の Safe Chain の値を保つこと、changelog と osv-scanner と `npm test` |
| textlint-rule-ja-space-around-phrase | 40 行目の「ローカルでも同じ 96 時間を使う」 | Safe Chain の設定 |
| ansible-playbooks | 無し | Update Policy の各項目。例外リストの説明を足す（3 を参照） |

public リポジトリから消した文は、外部の貢献者からは見えなくなる。Safe Chain、`exclude-newer`、Dependabot の cooldown がツールとして強制しているので、実害は小さいと判断した。

### 3. `aged_release` の例外リスト（ansible-playbooks）

`inventory/group_vars/all/site.yml` に共有値 `supply_chain_cooldown_exceptions` を足す。各要素は次のキーを持つ。

```yaml
supply_chain_cooldown_exceptions:
  - evidence: https://nodejs.org/en/blog/vulnerability/december-2026-security-releases
    source: oci:docker.io/library/node
    until: "2026-12-14"
    version: 24.24.0-bookworm-slim
```

- `source` は lookup の `_terms` と完全一致で比べる。
- `version` は、oci ならタグ、github-release と github-tag ならタグ名と完全一致で比べる。
- `evidence` は告知の URL である。lookup は値を検証せず、`https://` で始まることだけ確かめる。
- `until` は `YYYY-MM-DD` の日付（UTC）で、その日の始まりから要素は効かなくなる。例外のバージョンが 96 時間を過ぎた翌日にする。
- github-commit に例外は効かない。github-commit を `source` に書いた要素があれば lookup は失敗する。

lookup は `days` を求めるとき、`supply_chain_cooldown_exceptions` も変数から読む。候補のうち `version` が例外に載ったものは、経過時間を見ずに aged とみなす。ほかの候補は通常どおり `days` で判定し、そのうえでいちばん新しいものを返す。例外のバージョンより新しい候補が aged になれば、そちらが選ばれる。タグは同じ名前のまま中身を差し替えて push できるので、例外は `until` で必ず切れるようにする。採用した結果が例外によるものなら、lookup は Display の warning に `source`、`version`、`evidence`、`until` を出す。

oci の例外のバージョンは、push 時刻を取らずに digest を引く。github-tag の例外のタグは、リリース公開の経過時間と、コミットが既定ブランチに載ってからの経過時間の両方の確認を飛ばす。

例外の要素は、`until` を過ぎたら消す。AGENTS.md の Update Policy に、この運用と、要素ごとに証拠の URL が要ることを書く。102 行目の共有値の一覧にも `supply_chain_cooldown_exceptions` を足す。

### 4. Pullfrog のレビュー指示（actions）

`pullfrog/review-instructions.md` に次の規則を足す。

- 対象は、diff の中でバージョンが変わったすべてのパッケージ、アクション、イメージ、フックである。直接の依存に限らず、ロックファイルで上がった推移的依存も含める。通常の更新とセキュリティ更新は PR 本文から確実には見分けられないので、区別せずにすべての PR で確かめる。通常の更新は Dependabot の cooldown を通っているので、普通は確認を通る。
- 新しいバージョンの公開時刻は、公開元が記録した時刻で確かめる。npm は `https://registry.npmjs.org/<pkg>` の `time`、PyPI は `https://pypi.org/pypi/<pkg>/<ver>/json` の最も早い `upload_time_iso_8601`、GitHub Actions と GitHub Releases、pre-commit のフックは Release の `published_at`、Docker Hub はタグの `last_updated` を使う。
- 公開から 96 時間未満なら承認しない。変更を求め、公開時刻と、96 時間を過ぎる時刻を書く。
- 公開時刻が確かめられないときも承認しない。Release のないタグや ghcr.io のイメージがこれにあたる。こうした PR はメンテナが手でマージする。
- 例外として、ベンダー自身が修正版への即時更新を明示して求めていれば、96 時間未満でも経過時間を理由にはしない。即時更新の明示とは "update now" や "upgrade immediately" のような、更新を急ぐよう求める文言を指す。「X で修正」とだけ書いたアドバイザリや GHSA は数えない。
- 例外の証拠として見てよいのは、PR 本文（Dependabot が貼るベンダーのリリースノートを含む）と、リポジトリのコラボレーターが PR のコメントに貼った URL だけである。Pullfrog が自分で検索して見つけた発信は使わない。例外を使うときは、証拠の URL と該当する文言をレビューに引用する。経過時間以外の規則はそのまま当てはめる。

証拠を Pullfrog に探させないのは、common-standards の「エージェントが見つけた証拠はユーザーに見せてから採用する」とそろえるためである。今回の Node.js のような場合は、メンテナが nodejs.org のブログや公式アカウントの投稿の URL を PR にコメントすれば例外になる。

`configure.sh` で全リポジトリの `prompts.review` を更新する。これは Pullfrog の設定を書き換える外部への書き込みなので、ユーザーが実行するか、実行前に確認を取る。

経過時間を理由に変更を求めた PR は、96 時間を過ぎても自動では再レビューされない。メンテナが `@pullfrog` のメンションか `@dependabot rebase` で再レビューを起こす。

### 5. Node.js の更新

1 から 4 が入ってから行う。

- Mac: `brew upgrade node`（darwin のプレイブックの upgrade で上がる）。
- Ubuntu: NodeSource の apt を upgrade する（ubuntu のプレイブックの upgrade で上がる）。
- drivelens: 例外リストに `24.24.0-bookworm-slim` を載せてプレイブックを流す。
- continuum-github: 次回の実行で 24.24.0 を取る。作業は要らない。

プレイブックの実行は 1Password を使うので、ユーザーが実行する。

## 作業の順序とリポジトリ

1. chezmoi: common-standards と github-config スキル。`chezmoi apply` する。
2. actions: レビュー指示。`configure.sh` はユーザーの確認後に実行する。
3. 各リポジトリの AGENTS.md。それぞれ 1 コミットで main に直接入れる。
4. ansible-playbooks: `aged_release` の例外リストと AGENTS.md。`feat/cooldown-exception` ブランチから PR にする。この設計書と計画もここに置く。
5. Node.js の更新。

push と PR の作成はユーザーの確認を取ってから行う。

## 実装者に任せること

- common-standards の節の見出しと置く位置、文言。
- `aged_release` の内部の書き方（例外の読み込み、比較の場所、warning の文言）とテストの組み立て。テストは既存の `tests/test_aged_release.py` に足す。
- AGENTS.md の文の書き直し方。上の表の「消す」「残す」の範囲は守る。

## PR レビュー後の変更

PR #108 の Pullfrog のレビューを受けて、ユーザーの承認のうえで 3 の設計を次のように変えた。

- 例外は中身に固定する。要素に `content` キーを足し、キーは `content`、`evidence`、`source`、`until`、`version` の 5 つになる。`content` は、oci ならイメージの digest（`sha256:` と 64 桁の 16 進数）、github-release ならアセットの `digest`（同じ形式）、github-tag ならコミットの SHA（40 桁の 16 進数）である。解決した中身が `content` と一致したときだけ例外が効き、違えば通常のクールダウンに戻る。アセットを指定しない github-release は中身で識別できないので、例外は効かない。
- github-tag の例外が飛ばすのは経過時間の確認（リリースの公開時刻と、コミットが既定ブランチに載ってからの時刻）だけである。既定ブランチの照合（`branch`）、コミットが既定ブランチの今の先頭から辿れること、prerelease の方針（`prerelease=false`）は残す。
- `source` の種類が `oci:`、`github-release:`、`github-tag:` 以外の要素は、どの term を引いたときでも lookup を失敗させる。github-commit も同じで、その term を引いたときに限らない。
- `until` は暦として正しい日付であることも確かめる。
- warning は、例外で解決したので経過時間を確かめなかったことを伝え、`content`、`evidence`、`until` を出す。
- 今回の Node.js の証拠は、即時更新の文言（"Make sure to update to 26.15.0, 24.24.0, or 22.24.0 today."）がある公式アカウントの投稿 https://x.com/nodejs/status/2130689676541309307 にする。nodejs.org のブログは「Updates are now available」までで、即時更新を求めていない。
