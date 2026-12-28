# compose ファイルの diff をすべて表示する

## 目的

コンテナ更新のたびに、`--check --diff` で compose ファイルの変化（イメージのタグ、設定）を目で確かめられるようにする。現状、couchdb・litellm・nvr の 3 ロールは compose の `environment` に認証情報を直接書いているため、`Deploy compose file` タスクが `diff: false` になっており、変化が見えない。

## ゴール

- すべてのロールの `container | Deploy compose file` が diff を出す。
- 認証情報は check や apply のログに出ない。
- `<role>_container` タグだけで container コンポーネントが完結する。

## 非ゴール

- 認証情報の値や 1Password の参照先を変えること。
- 他ロール（mailboxd、drivelens、teslamate など）の構成を変えること。これらはすでに diff を出している。

## 制約

- `$` を含む値が Compose の変数展開で変わってはならない。
- restart は作成時の環境変数を保つため、`.env` の変更は新しいコンテナでしか反映されない。

## アプローチ

| 案 | 内容 | 判断 |
|---|---|---|
| `.env` + `env_file`（format: raw） | 認証情報を `/etc/compose/<role>/.env` に分け、compose から読む | 採用。mailboxd と同じ形で、raw なら `$` も変わらない |
| `${VAR}` 展開 | compose に `${VAR}` を書き、`.env` で値を与える | 不採用。`$` を含む値が展開で壊れる |
| Docker secrets | `/run/secrets` にファイルで渡す | 不採用。3 イメージとも環境変数で認証情報を受け取る |
| `diff: false` を外すだけ | compose をそのまま diff 表示 | 不採用。認証情報がログに出る |

## 設計

各ロール（couchdb、litellm、nvr）で次のようにする。

- `templates/env.j2` を追加し、認証情報の環境変数だけを `KEY=value` で並べる。
  - couchdb: `COUCHDB_USER`、`COUCHDB_PASSWORD`
  - litellm: `AWS_ACCESS_KEY_ID`、`AWS_SECRET_ACCESS_KEY`、`LITELLM_MASTER_KEY`、`LITELLM_SALT_KEY`
  - nvr: `FRIGATE_RTSP_USER`、`FRIGATE_RTSP_PASSWORD`、`FRIGATE_MQTT_USER`、`FRIGATE_MQTT_PASSWORD`
- `tasks/container.yml` の compose ディレクトリ作成の後に `container | Deploy environment file` を置く。dest は `/etc/compose/<role>/.env`、owner/group は root、mode は `"0600"`、`no_log: true`、notify は `Recreate <role>`。
- `templates/compose.yaml.j2` から認証情報を消し、`env_file: [{path: .env, format: raw}]` を足す。認証情報でない値（litellm の `AWS_REGION_NAME`）は `environment` に残す。
- `container | Deploy compose file` から `diff: false` とそのコメントを消し、mode を `"0644"` にする。
- `handlers/main.yml` に `Recreate <role>` を足す。`community.docker.docker_compose_v2` で `state: present`、`recreate: always`、check mode では動かさない。既存の `Restart <role>` は他タスクの notify 先なので残す。
- `tests/` に 3 ロール分のテストを足し、compose に認証情報が出ないこと、`env_file` の指定、`.env` タスクの mode・`no_log`・notify、`Recreate` handler、compose タスクに `diff: false` がないことを確かめる。

check mode では `.env` は書かれないが、compose ディレクトリは既存ホストにあり、初回ホストでは既存の「Start skipped」分岐でコンテナ起動が飛ばされる。

## ビルダーに任せること

- テストを 1 ファイルにまとめるかロールごとに分けるか。
- `env.j2` の値に改行が入らないことの扱い（現状の値は 1 行）。

## レビュー後の変更

PR #132 のレビューを受けて、設計を次のように変えた。

- ファイル名を `.env` から `credentials.env` に変えた。Compose はプロジェクトディレクトリの `.env` を変数展開用にも読み、`format: raw` より前に解析する。閉じていない引用符を含む値では `docker compose` が失敗し、エラーに値がそのまま出る。
- `Recreate <role>` handler をやめた。env ファイルの中身が変わると、`Start containers` の `compose up` がコンテナを作り直すので、handler があると 2 回作り直すことになる。
- CouchDB の起動待ちは、`Start containers` が changed のときに通知する `Wait for couchdb` handler で行う。config コンポーネントが HTTP を呼ぶ前に handler を flush するので、その前に `/_up` の応答を待てる。
- 移行時のガードは、すべての認証情報の変数名を grep し、`--diff` 指定時で、かつどの名前も見つからなかった（rc 1）ときだけ diff を出す。読み取りエラー（rc 2）のときは出さない。
