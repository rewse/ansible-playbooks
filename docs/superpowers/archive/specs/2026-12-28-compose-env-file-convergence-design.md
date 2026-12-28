# compose の env ファイルとコンテナ更新の整理（mailboxd・drivelens・teslamate）

## 目的

PR #132 のレビューで、couchdb・litellm・nvr について 2 つの問題が見つかった。同じ形の mailboxd・drivelens・teslamate も直す。

1. Compose はプロジェクトディレクトリの `.env` を変数展開用にも読み、`format: raw` より前に解析する。閉じていない引用符を含む値では `docker compose` が失敗し、エラーに値がそのまま出る。
2. env ファイルの中身が変わると、`compose up`（`state: present`）がコンテナを作り直す。そのうえ `recreate: always` の handler が通知されると、コンテナを 2 回作り直す。

## 調査結果

| ロール | `.env` の自動読み込み | 二重の作り直し |
|---|---|---|
| mailboxd | あり（`/etc/compose/mailboxd/.env`） | あり（env、config.yaml、compose の変更で `Recreate mailboxd`） |
| drivelens | なし（env ファイルは `/srv/drivelens/drivelens.env`） | あり（env と CA バンドルの変更で `Restart drivelens` が `recreate: always`） |
| teslamate | なし（env ファイルは `/srv/teslamate/*.env`） | あり（env、CA バンドル、datasource の変更で `Restart teslamate*` が `recreate: always`） |

drivelens と teslamate の env テンプレートは、秘密の値を `replace('$', '$$') | to_json` でエスケープしているので、`format: raw` がなくても値は変わらない。raw の追加は対象外にする。

## ゴール

- mailboxd の認証情報ファイルが Compose の変数展開に読まれない。
- env ファイルや compose ファイルの変更では、コンテナの作り直しが 1 回で済む。
- bind mount しているファイル（mailboxd の `config.yaml`、drivelens と teslamate の CA バンドル、teslamate の Grafana datasource）の変更では、従来どおりコンテナが再起動する。
- config コンポーネントだけをタグで流しても、env ファイルの変更がコンテナに反映される。

## 非ゴール

- env テンプレートの値やエスケープ方法を変えること。
- env ファイルと bind mount ファイルが同じ回に両方変わったときの、再起動 1 回分の重複をなくすこと。

## アプローチ

| 案 | 内容 | 判断 |
|---|---|---|
| env 変更は `state: present` の handler、bind mount 変更は `state: restarted` の handler | `compose up` は変化がなければ何もしないので、`Start containers` の後に handler が走っても作り直しは 1 回 | 採用。config タグだけの実行でも env の変更が反映される |
| env 変更の handler をなくし、`Start containers` に任せる | couchdb・litellm・nvr と同じ形 | 不採用。この 3 ロールは env ファイルを config コンポーネントで書くので、config タグだけの実行では反映されない |
| `recreate: always` の handler を残し、`Start containers` で env 変更時は飛ばす | 条件分岐で 1 回にする | 不採用。条件が増え、コンポーネント間で register を共有することになる |

## 設計

- 各ロールに `Update <service>` handler を置く。`community.docker.docker_compose_v2` で `state: present`、`recreate` は指定しない。env ファイルのタスクがこれを通知する。
- bind mount ファイルのタスクは `Restart <service>` handler を通知する。`state: restarted` にする。
- handler の並びは `Update` を `Restart` より前にする。
- compose ファイルのタスクは handler を通知しない。直後の `Start containers` が反映する。
- 既存の条件（check mode では動かさない、drivelens の `__drivelens_compose_file.stat.exists`、teslamate の `services`・`pull: never`）と、mailboxd の `wait: true`・`wait_timeout: 120` は引き継ぐ。
- mailboxd の env ファイルを `/etc/compose/mailboxd/credentials.env` にし、compose の `env_file` を `path: credentials.env`（`format: raw`）にする。
- mailboxd の container コンポーネントで、compose ファイルを書いた直後、`Start container` より前に、古い `/etc/compose/mailboxd/.env` を消すタスクを置く。`Start container` の時点で古い `.env` が残っていると、Compose がそれを変数展開用に解析してしまうため。compose が `credentials.env` を指した後に消すので、config タグだけの実行でも compose が存在しないファイルを指すことはない。全ホストで消えたら、このタスクは削除する。
- 移行の最初の 1 回は、container コンポーネントを含めて流す（マージ後の apply で行う）。古い compose が残るホストで config タグだけを最初に流すと、`credentials.env` は書かれるが compose は古い `.env` を指したままなので、新しい値は反映されない。この 1 回のために互換処理は入れない（ビルダーの判断）。
- テストは既存の `tests/test_mailboxd.py`、`tests/test_drivelens.py`、`tests/test_teslamate_grafana_datasource.py` を更新する。

## ビルダーに任せること

- handler のコメントの文言。
