# ANA カード年間決済額センサー 実装計画

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** GnuCash から現在の集計期間の ANA カード決済額を集計し、Home Assistant のセンサーと 290 万円の通知にする。

**Architecture:** Home Assistant の package ファイル `ana_card.yaml` に、毎日一回と起動時に `sql.query` を実行するトリガー型テンプレートを置き、累計のセンサーと 290 万円以上で on になる binary sensor を作る。接続 URL と科目の GUID は Ansible の変数から `secrets.yaml` に書き出し、`!secret` で読む。通知は `automations-info.yaml` のオートメーションが binary sensor の off から on への変化で送る。

**Tech Stack:** Ansible（`roles/homeassistant`）、Home Assistant（trigger-based template、`sql.query`）、PostgreSQL 16（Aurora `rewse-pg` の `gnucash` データベース）、pytest（ローカルの `initdb`/`pg_ctl` で SQL を検証）

**Spec:** `docs/superpowers/archive/specs/2026-12-12-ana-card-spend-sensor-design.md`

## Global Constraints

- 集計期間は 12 月 16 日から翌年 12 月 15 日。最初の期間は 2026-12-16 に始まり、それより前の日付では期間を作らない。
- 通知のしきい値は 2,900,000 円。通知先は `notify.tats_devices`。
- 数えるのは、相手科目が `EXPENSE` 型か `ASSET` 型で、除外 GUID（手数料、利息、ANA Pay）に入らない取引だけ。`BANK`、`CASH`、`INCOME`、`STOCK`、`CREDIT` などが相手の分は数えない。迷ったら少なく数える。
- 払い戻しは累計から引く。ANA Pay での決済は数えない。
- DB には読み取り専用ロールで `sslmode=verify-full` で接続し、照合するホスト名は `rewse-pg.cluster-c8xun5aepybs.ap-northeast-1.rds.amazonaws.com`。
- public リポジトリなので、科目名、金額、個人の取引をコミットしない（テストのデータは架空の名前と金額にする）。科目の GUID は置いてよい。
- YAML で定義するエンティティの `unique_id` はエンティティ ID と同じにする。
- AGENTS.md の Ansible 規約に従う（変数は `homeassistant_` 接頭辞、`mode` は `"0644"` 形式、`no_log`、`changed_when` など）。

## Review Focus

- `sql.query` が `WITH` で始まる問い合わせを SELECT として受け付けること。受け付けないと毎日エラーになり、センサーが値を持たない。Task 5 で実機の結果を確かめる。
- 問い合わせが失敗したとき、センサーが前回の値を保つこと（0 にならない）。Home Assistant のトリガー型テンプレートはアクションが失敗すると更新しない前提なので、Task 4 でエラーのログが出たときの状態を確かめ、前提が違えば `continue_on_error` と availability で前回の値を保つ形に直す。
- 一つの取引に費用とポイント払いが混ざるとき、カードの請求額より多く数えないこと。Task 1 の `test_mixed_payment_counts_only_card_amount` で固定する。
- 三つ以上の split を持つ取引で二重に数えないこと。Task 1 の `test_split_purchase_counted_once` で固定する。
- Home Assistant の再起動や問い合わせの一時的な失敗で、通知が二度届かないこと。Task 3 の `from: "off"` を確かめるテストで固定する。

---

## File Structure

- Create: `roles/homeassistant/files/ana_card.yaml`: package。トリガー型テンプレート（SQL、センサー、binary sensor）だけを持つ。
- Modify: `roles/homeassistant/templates/configuration.yaml.j2`: `homeassistant:` に `packages:` を足して `ana_card.yaml` を読む。
- Modify: `roles/homeassistant/vars/main.yml`: `homeassistant_config_files` に `ana_card.yaml`、新しい変数 `homeassistant_gnucash`。
- Modify: `roles/homeassistant/templates/secrets.yaml.j2`: `gnucash_*` の 4 キー。
- Modify: `roles/homeassistant/tasks/configuration.yml`: RDS の CA バンドルを config ディレクトリに置く。
- Modify: `roles/homeassistant/files/automations-info.yaml`: 通知のオートメーション。
- Create: `tests/test_homeassistant_ana_card.py`: SQL と設定のテスト。

### エンティティと名前

| ID（= `unique_id`） | 名前 | 内容 |
| --- | --- | --- |
| `sensor.ana_card_annual_spend` | ANA Card Annual Spend | 累計（`JPY`）。属性 `Start Date`、`End Date`、`Latest Date`、`Card` |
| `binary_sensor.ana_card_annual_spend_near_goal` | ANA Card Annual Spend Near Goal | 累計が 2,900,000 以上で on |
| `automation.info_ana_card_annual_spend` | INFO: ANA Card Annual Spend | binary sensor が off から on で通知 |

### secrets のキー

| キー | 値 |
| --- | --- |
| `gnucash_db_url` | `postgresql://<user>:<password>@<tls host>:5432/gnucash?sslmode=verify-full&sslrootcert=/config/rds-global-bundle.pem`（ユーザー名とパスワードは URL エンコードする） |
| `gnucash_ana_card_account` | 集計対象のカード科目の GUID |
| `gnucash_ana_card_excluded_accounts` | 除外する相手科目の GUID をカンマでつないだ文字列 |
| `gnucash_ana_card_first_period_start` | `2026-12-16` |

---

### Task 1: 集計の SQL とテスト

**Files:**
- Create: `roles/homeassistant/files/ana_card.yaml`
- Create: `tests/test_homeassistant_ana_card.py`

**Interfaces:**
- Produces: `ana_card.yaml` の `template[0].actions` に、`variables` ステップ（`card_account`、`excluded_accounts`、`first_period_start` を `!secret` から、`today` を `{{ now().date() }}` から）と、`response_variable: spend` の `sql.query` ステップ。SQL は Jinja 変数 `today`、`first_period_start`、`card_account`、`excluded_accounts` だけを使い、0 行（期間外）か 1 行を返す。列は `start_date`、`end_date`、`total`、`latest_date`、`card_name`。
- Produces: テストの補助関数 `load_package() -> dict`（`!secret ` を取り除いて読む）と `render_query(**values) -> str`（`jinja2.Template` で SQL を描画）。

- [ ] **Step 1: テストを書く**

`tests/test_homeassistant_ana_card.py` に `AnaCardQueryTest(unittest.TestCase)` を作る。`setUpClass` で `shutil.which("initdb")` がなければ `skipTest`、あれば一時ディレクトリに `initdb -A trust`、`pg_ctl -w start -o "-k <dir> -c listen_addresses=''"` で起動し、`tearDownClass` で `pg_ctl -m fast stop`。最小のスキーマ（`accounts(guid, name, account_type)`、`transactions(guid, post_date timestamp)`、`splits(guid, tx_guid, account_guid, value_num bigint, value_denom bigint)`）を作り、各テストは `psql -X -v ON_ERROR_STOP=1 -At -F '|'` で `render_query(...)` を流して結果を読む。金額は `value_denom = 1`、GnuCash と同じくカードへの請求はカード split が負、相手 split が正。

架空の科目：カード `card`（CREDIT）、別のカード `other_card`（CREDIT）、`food`（EXPENSE）、`fees`（EXPENSE、除外）、`interest`（EXPENSE、除外）、`ana_pay`（ASSET、除外）、`prepaid`（ASSET）、`bank`（BANK）、`cash`（CASH）、`cashback`（INCOME）、`points`（STOCK）。`today=2027-03-01`、`first_period_start=2026-12-16`、`excluded_accounts="fees,interest,ana_pay"` を既定にする。

| テスト名 | データ | 期待 |
| --- | --- | --- |
| `test_purchase_counted` | 2027-01-10 food 10,000 | total 10000、latest 2027-01-10、start 2026-12-16、end 2027-12-15、card_name `card` |
| `test_prepaid_charge_counted` | prepaid 3,000 | 3000 |
| `test_excluded_counterparts_not_counted` | fees 16,500、interest 263、ana_pay 5,000 | 0 |
| `test_non_purchase_counterparts_not_counted` | bank からの引き落とし（カード split が正）50,000、cashback 300、cash 20,000、points 1,000 | 0 |
| `test_refund_subtracted` | food 10,000 と food の払い戻し −4,000 | 6000 |
| `test_split_purchase_counted_once` | 一つの取引で food 6,000 と prepaid 4,000、カード −10,000 | 10000 |
| `test_mixed_payment_counts_only_card_amount` | 一つの取引で food 10,000、カード −8,000、points −2,000 | 8000 |
| `test_other_card_not_counted` | other_card で food 9,999 | 0 |
| `test_period_boundaries` | 2026-12-15 と 2027-12-16 に food 各 1,000、2026-12-16 と 2027-12-15 に food 各 100、`today=2027-12-15` | 200 |
| `test_next_period_starts_on_december_16` | `today=2027-12-16`、2027-12-15 に food 1,000 | 1 行、start 2027-12-16、total 0 |
| `test_no_transactions_returns_zero` | 空 | 1 行、total 0、latest 空 |
| `test_before_first_period_returns_no_row` | `today=2026-12-12` | 0 行 |

`AnaCardPackageTest` も作り、`load_package()` で次を確かめる：`template` がちょうど 1 件、その `triggers` が `trigger: time`（`at` が秒まで指定された時刻）と `trigger: homeassistant`（`event: start`）の 2 件、`actions` の `sql.query` が `response_variable: spend` を持つ、センサーと binary sensor の `unique_id` が上の表どおり、binary sensor の `state` に `2900000` が入っている。

- [ ] **Step 2: テストが失敗するのを確かめる**

Run: `uv run --with pytest --with ansible-core pytest tests/test_homeassistant_ana_card.py -v`
Expected: `ana_card.yaml` がないので FAIL（FileNotFoundError）。

- [ ] **Step 3: `roles/homeassistant/files/ana_card.yaml` を書く**

package の中身は `template:` の 1 件だけ。トリガーは毎日 `"04:41:23"` と起動時。`actions` は `variables` と `sql.query`（`db_url: !secret gnucash_db_url`）。センサーは `availability: "{{ spend.result | count > 0 }}"`、`state: "{{ spend.result[0].total }}"`、`unit_of_measurement: "JPY"`、`state_class: total`、`icon: "mdi:airplane"`、属性 `Start Date`、`End Date`、`Latest Date`、`Card`。binary sensor は同じ availability で `state: "{{ spend.result[0].total | float(0) >= 2900000 }}"`。`total` と `latest_date` の型は response の変換（Decimal は float、date は ISO 文字列）に従う。

SQL はこの形にする。期間の計算、カード split の合計、相手科目の振り分け、取引ごとの上限が肝なので、意味を変えずに書く。

```sql
WITH params AS (
  SELECT DATE '{{ today }}' AS today,
         DATE '{{ first_period_start }}' AS first_start,
         '{{ card_account }}'::text AS card,
         string_to_array('{{ excluded_accounts }}', ',') AS excluded
),
period AS (
  SELECT make_date(extract(year FROM today)::int
                   - CASE WHEN to_char(today, 'MM-DD') < '12-16' THEN 1 ELSE 0 END,
                   12, 16) AS start_date,
         first_start
  FROM params
),
active AS (
  SELECT start_date, (start_date + INTERVAL '1 year' - INTERVAL '1 day')::date AS end_date
  FROM period WHERE start_date >= first_start
),
card_tx AS (
  SELECT s.tx_guid, max(t.post_date)::date AS post_date,
         -sum(s.value_num::numeric / s.value_denom) AS card_amount
  FROM splits s
  JOIN transactions t ON t.guid = s.tx_guid
  CROSS JOIN params p CROSS JOIN active a
  WHERE s.account_guid = p.card
    AND t.post_date::date BETWEEN a.start_date AND a.end_date
  GROUP BY s.tx_guid
),
counted AS (
  SELECT c.post_date, c.card_amount,
         coalesce(sum(o.value_num::numeric / o.value_denom)
                  FILTER (WHERE acc.account_type IN ('EXPENSE', 'ASSET')
                            AND NOT acc.guid = ANY (p.excluded)), 0) AS countable
  FROM card_tx c
  JOIN splits o ON o.tx_guid = c.tx_guid
  JOIN accounts acc ON acc.guid = o.account_guid
  CROSS JOIN params p
  WHERE o.account_guid <> p.card
  GROUP BY c.tx_guid, c.post_date, c.card_amount
)
SELECT a.start_date, a.end_date,
       coalesce(sum(CASE WHEN c.countable > 0 THEN least(c.card_amount, c.countable)
                         ELSE c.countable END), 0) AS total,
       max(c.post_date) FILTER (WHERE c.countable <> 0) AS latest_date,
       (SELECT name FROM accounts, params WHERE guid = params.card) AS card_name
FROM active a
LEFT JOIN counted c ON true
GROUP BY a.start_date, a.end_date
```

- [ ] **Step 4: テストが通るのを確かめる**

Run: `uv run --with pytest --with ansible-core pytest tests/test_homeassistant_ana_card.py -v`
Expected: 全件 PASS（`initdb` のない環境では SQL のテストだけ skip）。

- [ ] **Step 5: コミット**

```bash
git add roles/homeassistant/files/ana_card.yaml tests/test_homeassistant_ana_card.py
git commit -m "feat(homeassistant): add the ANA card annual spend sensor"
```

### Task 2: 接続、変数、package の読み込み

**Files:**
- Modify: `roles/homeassistant/templates/configuration.yaml.j2`
- Modify: `roles/homeassistant/vars/main.yml`
- Modify: `roles/homeassistant/templates/secrets.yaml.j2`
- Modify: `roles/homeassistant/tasks/configuration.yml`
- Test: `tests/test_homeassistant_ana_card.py`

**Interfaces:**
- Consumes: Task 1 の `!secret` のキー名 4 つ。
- Produces: `homeassistant_gnucash` 辞書（`username`、`password`、`tls_host`、`ana_card_account`、`excluded_accounts`（リスト）、`first_period_start`、`ca_checksum`）。

- [ ] **Step 1: 読み取り専用ロールの資格情報を用意する（ユーザー作業）**

ユーザーに、`ansible` vault に item `PostgreSQL - homeassistant_gnucash`（username `homeassistant_gnucash`、生成したパスワード）を作ってもらい、item ID を受け取る。

- [ ] **Step 2: ロールを作る**

メモリ `aurora-teslamate-db-roles` の手順で、fox から `postgres` として `CREATE ROLE homeassistant_gnucash LOGIN PASSWORD ...; ALTER ROLE homeassistant_gnucash SET default_transaction_read_only = on;` を実行し、`SET ROLE gnucash` のうえで `gnucash` データベースの CONNECT、`public` の USAGE、全テーブルの SELECT、`ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES` を付与する。パスワードは `op read` から標準入力で渡し、コマンド行やログに出さない。実行前に SQL をユーザーに見せて承認をもらう。

Verify: 新しいロールで `SELECT count(*) FROM accounts;` が通り、`CREATE TEMP TABLE x ();` が read-only のエラーになる。

- [ ] **Step 3: 科目の GUID を調べる**

gnucash スキルの読み取り専用の問い合わせで、SFC のカード科目、`Expenses:Fees`、`Expenses:Interest`、`Prepaid:ANA Pay` の GUID を調べる。名前はコミットしない。

- [ ] **Step 4: テストを書く**

`AnaCardWiringTest` に次を足す：`configuration.yaml.j2` の `homeassistant:` に `packages:` があり `ana_card: !include ana_card.yaml` を含む、`homeassistant_config_files` に `ana_card.yaml` がある（アルファベット順を保つ）、`secrets.yaml.j2` に 4 キーがある、`vars/main.yml` の `ana_card_account` と `excluded_accounts` の各値が `^[0-9a-f]{32}$` に一致する（`vars/main.yml` は `yaml.safe_load` で読める。`op read` の Jinja は文字列のまま残る）。

- [ ] **Step 5: テストが失敗するのを確かめる**

Run: `uv run --with pytest --with ansible-core pytest tests/test_homeassistant_ana_card.py -v`
Expected: `AnaCardWiringTest` が FAIL。

- [ ] **Step 6: 配線を書く**

`vars/main.yml` に `homeassistant_gnucash` を足す。ユーザー名とパスワードは Step 1 の item から `op read`、`tls_host` は上の Global Constraints の値、`first_period_start: "2026-12-16"`、`ca_checksum` は今 `https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem` が返す内容の sha256。`ana_card_account` の前に、JCB の SFC が届いたらその科目の GUID に替えて `homeassistant_configuration` を流す、というコメントを英語で書く。`secrets.yaml.j2` の 4 キーは `[% %]` で書き、URL のユーザー名とパスワードは `urlencode` を通す。`configuration.yml` の secrets の前に、`ansible.builtin.get_url` で CA バンドルを `/srv/homeassistant/config/rds-global-bundle.pem`（`"0644"`、checksum 付き、`notify: Restart Home Assistant`）に置くタスク `configuration | Download RDS CA bundle` を足す。

- [ ] **Step 7: テストと lint が通るのを確かめる**

Run: `uv run --with pytest --with ansible-core pytest tests -q` と `uvx --with pre-commit-uv==4.3.0 pre-commit@4.6.2 run --all-files --show-diff-on-failure`（新しいファイルは先に `git add`）
Expected: どちらも成功。

- [ ] **Step 8: コミット**

```bash
git add roles/homeassistant tests/test_homeassistant_ana_card.py
git commit -m "feat(homeassistant): connect the ANA card spend sensor to GnuCash"
```

### Task 3: 290 万円の通知

**Files:**
- Modify: `roles/homeassistant/files/automations-info.yaml`
- Test: `tests/test_homeassistant_ana_card.py`

**Interfaces:**
- Consumes: `binary_sensor.ana_card_annual_spend_near_goal`、`sensor.ana_card_annual_spend` の属性 `Latest Date`。

- [ ] **Step 1: テストを書く**

`AnaCardNotificationTest.test_notifies_once_on_crossing`: `automations-info.yaml` の `id: automation.info_ana_card_annual_spend` が 1 件あり、トリガーが `trigger: state`、`entity_id: binary_sensor.ana_card_annual_spend_near_goal`、`from: "off"`、`to: "on"`。アクションが `notify.tats_devices` で、`message` に `ana_card_annual_spend` と `Latest Date` を含み、`data.url` が `/lovelace/others`。

- [ ] **Step 2: テストが失敗するのを確かめる**

Run: `uv run --with pytest --with ansible-core pytest tests/test_homeassistant_ana_card.py -v`
Expected: `AnaCardNotificationTest` が FAIL。

- [ ] **Step 3: オートメーションを書く**

`automation.info_hills_card` の後ろ（ID のアルファベット順）に置く。`from: "off"` にするのは、起動時の復元や問い合わせ失敗からの回復（`unavailable` から `on`）で二度送らないため、とコメントする。タイトルは `"✈️ ANA Card"`、本文は日本語で、累計（円）、最新の取引日、「ANA のご利用実績照会で確認してください」を入れる。

- [ ] **Step 4: テストが通るのを確かめる**

Run: `uv run --with pytest --with ansible-core pytest tests -q`
Expected: PASS。

- [ ] **Step 5: コミット**

```bash
git add roles/homeassistant/files/automations-info.yaml tests/test_homeassistant_ana_card.py
git commit -m "feat(homeassistant): notify when ANA card spend nears the goal"
```

### Task 4: fox への反映と実機での確認

**Files:** なし（Task 5 のダッシュボードは Home Assistant の storage に入る）

- [ ] **Step 1: check mode で差分を見る**

Run: `direnv exec /Volumes/ExternalHD/git/ansible-playbooks ansible-playbook home-primary.yml --tags homeassistant_configuration,homeassistant_automation --check --diff`（worktree から。ユーザーの承認を得てから）
Expected: 変わるのは `configuration.yaml`、`secrets.yaml`（no_log）、`ana_card.yaml`、CA バンドル、`automations-info.yaml` だけ。exit 0。

- [ ] **Step 2: 適用する**

同じコマンドから `--check --diff` を外して実行し、Home Assistant の起動を待ってから `automation.reload` を呼ぶ。2 回目の実行が `changed=0` になることも確かめる。

- [ ] **Step 3: 過去の期間で数字を確かめる**

今日（2026-12-12）は最初の期間の前なので、センサーは unavailable になるのが正しい。数字は、Task 1 の SQL を `today=2026-12-15`、`first_period_start=2025-12-16` で描画し、新しいロールで実行して確かめる。結果を、gnucash スキルの取引一覧（同じ期間のカード科目）から手で足した額と比べ、差があれば取引ごとに理由を説明できることを確かめる。金額はチャットにだけ出す。

- [ ] **Step 4: Home Assistant の中で問い合わせが通るのを確かめる**

mcporter で `homeassistant.update_entity` を `sensor.ana_card_annual_spend` に呼ぶ。`sudo docker logs homeassistant` の `sql` と `template` の行にエラーがなく、状態が `unavailable`（期間前で 0 行）であることを確かめる。エラーがあれば `WITH` が SELECT と判定されていない可能性を先に疑う。

### Task 5: ダッシュボード

- [ ] **Step 1: `others` ビューにカードを足す**

mcporter スキルを読んでから、storage の Lovelace の `others` ビューに entities カードを足す。行は `sensor.ana_card_annual_spend`、300 万円までの残り（テンプレートの行か属性）、属性 `Latest Date`。追加前にビューの現在の設定を読み、まるごと書き戻す。

- [ ] **Step 2: ユーザーに見てもらう**

画面のスクリーンショットか、カードの設定をユーザーに見せて、期間前は unavailable と出ることを伝える。
