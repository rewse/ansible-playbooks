# リビング南床暖房の 2 ゾーン化 設計

## 背景と目的

深夜に `script.darken_living_room` が床暖房を消しても、実機の南面がついたまま残る。2026-12-13 に HA から各ゾーンを個別に操作して原因を確かめた。

リンナイの熱源機 (192.168.0.196) は、ECHONET Lite の床暖房インスタンスを 3 つ公開している。実際の床は南と北の 2 面で、南面は温水回路を 2 本使っている。

| インスタンス | 設置場所 (0x81) | 現在の HA デバイス名 | 実機 |
|---|---|---|---|
| 0x027B01 | 0x09 | Floor Heater South | 南 (回路 1) |
| 0x027B02 | 0x08 | Floor Heater Disabled | 南 (回路 2) |
| 0x027B03 | 0x0B | Floor Heater North | 北 |

リモコンで南をオンにすると、01 と 02 が約 0.7 秒差で両方オンになる。実機の南面は、01 と 02 のどちらかがオンならつく。HA は 01 しか南として扱っておらず、02 は 2026-12-13 までエンティティ登録で無効だったので、状態も見えていなかった。HA が 01 と北を消しても 02 が残り、南面が暖まり続ける。

目的は、HA から南面を操作したとき、常に 01 と 02 がそろって動くようにすること。

## ゴール

- 深夜のスクリプト、暖房の自動制御、南北の同期オートメーション、Alexa が南面を 1 つの単位として扱う。
- 南面の状態は、01 と 02 のどちらかがオンならオンとして見える。

## 非ゴール

- 01 と 02 の温度レベル (`set_temperature_level_by_15_steps`) などをそろえること。今回は運転状態だけを扱う。
- 2026-11-30 に両ゾーンが勝手にオンへ戻った件の原因調査。
- 片方の回路だけで南面のどこが暖まるかの確認。

## アンチゴール

- 南面を消したつもりで、片方の回路が残る状態を残すこと。

## 検討した方式

| 方式 | 内容 | トレードオフ |
|---|---|---|
| (a) 個別列挙 | スクリプトと各オートメーションで 01 と 02 を並べる | 変更は小さい。参照箇所ごとに 02 を書き忘れる余地が残る。同期オートメーションのトリガーと条件が増える |
| (b) テンプレートスイッチ | `template` の switch で状態式とオン・オフ動作を書く | 1 つの単位にできる。状態式と動作を自分で保守する |
| (c) switch group | `group` プラットフォームの switch で 01 と 02 をまとめる | 1 つの単位にできる。`all: false` (既定) でどちらかオンならオンになり、実機の動きと一致する。設定はメンバーを並べるだけで済む |

ユーザーは (c) を選んだ。リポジトリは `lights.yaml` で light group を YAML 定義しており、同じ書き方にそろう。

## 設計

### エンティティ

ユーザーは履歴を引き継がなくてよいとした。

- 01 のデバイス名を `Floor Heater South Primary` に変え、配下のエンティティ ID を `living_room_floor_heater_south_*` から `living_room_floor_heater_south_primary_*` に変える。
- 02 のデバイス名を `Floor Heater South Secondary` に変え、配下のエンティティ ID を `living_room_floor_heater_2_*` から `living_room_floor_heater_south_secondary_*` に変える。
- 新しく `roles/homeassistant/files/switches.yaml` に switch group を定義する。エンティティ ID と `unique_id` は `switch.living_room_floor_heater_south`、表示名は `Floor Heater South`、メンバーは 01 と 02 の運転状態スイッチ。
- `configuration.yaml.j2` に `switch: !include switches.yaml` を加え、`homeassistant_config_files` に `switches.yaml` を加える。

デバイス名とエンティティ ID の変更は、HA の登録情報をライブで書き換える。リポジトリには残らない。switch group はメンバーの ID を参照するので、登録情報の変更を先に済ませてからリポジトリの設定をデプロイする。

### 参照の置き換え

`switch.living_room_floor_heater_south_operation_status` を参照している次の箇所を、`switch.living_room_floor_heater_south` に置き換える。

- `scripts.yaml` の `darken_living_room`
- `automations-living-room-climates.yaml` の `automation.living_room_toggle_ac_heat`、`automation.living_room_toggle_floor_heating`、`automation.living_room_sync_floor_heater_operation_status`
- `alexa.yaml` の公開リストと `entity_config` (名前「リビングの床暖房」はそのまま)
- テスト: `tests/test_homeassistant_floor_heater_sync.py`、`roles/homeassistant/tests/echonet_floor_heater_migration.yml`、`roles/homeassistant/tests/floor_heater_operation_status_sync.yml`
- ダッシュボード (ライブ): `dashboard-climate` と `lovelace` のタイルカード 3 枚

`echonet_floor_heater_migration.yml` は、以前のテンプレートスイッチを外したときの確認として「`switches.yaml` が存在しないこと」を検証している。この検証は、`switches.yaml` に旧エンティティ (`switch.living_room_floor_heating`、`switch.study_floor_heating`) が含まれないことの検証に置き換える。

### 同期オートメーション

南北の同期は、南のトリガーと条件を group で見る。リモコンで南をつけると、01 が先にオンになった時点で group もオンになる。10 秒後に同期が北をつける動きは今と同じ。同期が南を消すときは group を消すので、01 と 02 の両方が消える。

## 検証

- `uv run --with pytest --with ansible-core pytest tests` と、変更したロールのテストプレイブック、pre-commit が通る。
- タグを絞って fox に適用し、HA の再起動後に group の状態が 01 と 02 から正しく出ることを確かめる。
- 昼間に、ユーザーにリモコンを見てもらいながら、group をオフにして南面が実際に消えることを確かめる。リモコンが操作のたびに音声案内を鳴らすので、夜間は試さない。

## ビルダーに任せること

- 適用に使うタグの選び方。
- 登録情報を書き換える手順 (mcporter の WebSocket 呼び出しなど)。
