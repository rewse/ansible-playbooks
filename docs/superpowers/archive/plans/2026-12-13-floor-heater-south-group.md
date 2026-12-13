# リビング南床暖房の switch group 化 実装計画

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** リビング南面の 2 ゾーン (ECHONET 0x027B01 と 0x027B02) を switch group `switch.living_room_floor_heater_south` にまとめ、HA の南面の操作をすべてこの group 経由にする。

**Architecture:** `roles/homeassistant/files/switches.yaml` に `group` プラットフォームの switch を 1 つ定義し、`configuration.yaml.j2` から読み込む。既存の 01 の運転状態スイッチへの参照をすべて group に置き換える。01 と 02 のデバイス名とエンティティ ID は、HA の登録情報をライブで書き換える。

**Tech Stack:** Home Assistant YAML 設定、Ansible (`roles/homeassistant`)、pytest + PyYAML + jinja2、ansible-core の assert テストプレイブック、mcporter (`home-assistant` サーバー)

**Spec:** `docs/superpowers/archive/specs/2026-12-13-floor-heater-south-group-design.md`

## Global Constraints

- group: エンティティ ID と `unique_id` は `switch.living_room_floor_heater_south`、`name` は `"Floor Heater South"`、`entities` は次の順で 2 つ。`all` は書かない (既定の `false`)。
  - `switch.living_room_floor_heater_south_primary_operation_status`
  - `switch.living_room_floor_heater_south_secondary_operation_status`
- 01 のデバイス名は `Floor Heater South Primary`、エンティティ ID の接頭辞は `living_room_floor_heater_south_` から `living_room_floor_heater_south_primary_` に変える。
- 02 のデバイス名は `Floor Heater South Secondary`、エンティティ ID の接頭辞は `living_room_floor_heater_2_` から `living_room_floor_heater_south_secondary_` に変える。
- 旧 ID `switch.living_room_floor_heater_south_operation_status` は、`roles/homeassistant/files/` と `tests/` と `roles/homeassistant/tests/` から消す。`docs/superpowers/archive/` は変更しない。
- 北 `switch.living_room_floor_heater_north_operation_status` は変えない。
- Alexa の表示名「リビングの床暖房」は変えない。
- 床暖房の実機を動かす確認は昼間だけ行い、ユーザーがリモコンを見ているときに限る。リモコンが操作のたびに音声案内を鳴らす。
- YAML の文字列は二重引用符、Jinja 内は単一引用符 (AGENTS.md の Quoting)。

## Review Focus

- リモコンが 01 と 02 を約 0.7 秒差でつけるので、02 だけがオンの瞬間がある。group は `all` を書かない既定のままにし、どちらかがオンならオンになる必要がある。Task 1 のテスト `test_south_group_is_on_when_any_member_is_on` で固定する。
- 同期オートメーションの template 条件は `states.switch.<object_id>.last_changed` を参照する。group の object_id `living_room_floor_heater_south` に変わっても、条件の両側で同じ ID を使っている必要がある。Task 2 で `tests/test_homeassistant_floor_heater_sync.py` の `SOUTH` を変え、既存の 4 テストで固定する。
- Alexa は `include_entities` と `entity_config` の 2 か所に同じ ID を持つ。片方だけ変えると、名前のない公開か、効かない設定になる。Task 2 のテスト `test_alexa_exposes_south_group_with_name` で固定する。
- 登録情報の書き換えより先に group をデプロイすると、メンバーが存在せず group が unavailable になる。Task 3 の手順の順序 (書き換えてからデプロイ) で防ぐ。
- ダッシュボードなど HA のストレージ側に旧 ID が残ると、カードが「エンティティがない」表示になる。Task 3 の `ha_search` と `ha_config_get_dashboard` の確認で固定する。

---

### Task 1: switch group を定義する

**Files:**
- Create: `roles/homeassistant/files/switches.yaml`
- Modify: `roles/homeassistant/templates/configuration.yaml.j2` (`light: !include lights.yaml` の行の近く、既存の並びに合わせる)
- Modify: `roles/homeassistant/vars/main.yml` (`homeassistant_config_files` に `switches.yaml` をアルファベット順で追加。`sensors.yaml` と `templates.yaml` の間)
- Modify: `roles/homeassistant/tests/echonet_floor_heater_migration.yml` (「Check retired switch file」と、それを使う assert)
- Test: `tests/test_homeassistant_floor_heater_sync.py`

**Interfaces:**
- Produces: `switch.living_room_floor_heater_south` (group)。Task 2 と Task 3 がこの ID を使う。

- [ ] **Step 1: 失敗するテストを書く**

`tests/test_homeassistant_floor_heater_sync.py` に、定数と新しいクラスを加える。

```python
SOUTH_GROUP = "switch.living_room_floor_heater_south"
SOUTH_MEMBERS = [
    "switch.living_room_floor_heater_south_primary_operation_status",
    "switch.living_room_floor_heater_south_secondary_operation_status",
]


class FloorHeaterSouthGroupTest(unittest.TestCase):
    """The south floor uses two ECHONET zones; HA controls them as one group."""

    def setUp(self):
        switches = yaml.safe_load((FILES / "switches.yaml").read_text())
        matches = [s for s in switches if s.get("unique_id") == SOUTH_GROUP]
        self.assertEqual(len(matches), 1)
        self.group = matches[0]

    def test_south_group_contains_both_zones(self):
        self.assertEqual(self.group["platform"], "group")
        self.assertEqual(self.group["name"], "Floor Heater South")
        self.assertEqual(self.group["entities"], SOUTH_MEMBERS)

    def test_south_group_is_on_when_any_member_is_on(self):
        # The south floor heats while either zone is on.
        self.assertNotIn("all", self.group)

    def test_switches_file_is_included(self):
        configuration = (
            REPO_ROOT / "roles" / "homeassistant" / "templates" / "configuration.yaml.j2"
        ).read_text()
        self.assertIn("switch: !include switches.yaml", configuration)
        role_vars = yaml.safe_load(
            (REPO_ROOT / "roles" / "homeassistant" / "vars" / "main.yml").read_text()
        )
        self.assertIn("switches.yaml", role_vars["homeassistant_config_files"])
```

`vars/main.yml` は Jinja の `lookup` を文字列として含むだけなので、`yaml.safe_load` で読める。

- [ ] **Step 2: テストが失敗することを確かめる**

Run: `uv run --with pytest --with ansible-core pytest tests/test_homeassistant_floor_heater_sync.py -v`
Expected: `FloorHeaterSouthGroupTest` の 3 テストが `FileNotFoundError: ... switches.yaml` で ERROR。既存の 4 テストは PASS。

- [ ] **Step 3: `switches.yaml` を作り、読み込みを加える**

`switches.yaml` は Global Constraints の値で 1 要素のリストにする (`lights.yaml` の書式に合わせ、`platform`、`unique_id`、`name`、`entities` の順)。`configuration.yaml.j2` に `switch: !include switches.yaml` を、`vars/main.yml` の `homeassistant_config_files` に `switches.yaml` を加える。

- [ ] **Step 4: テストが通ることを確かめる**

Run: `uv run --with pytest --with ansible-core pytest tests/test_homeassistant_floor_heater_sync.py -v`
Expected: 7 テストすべて PASS。

- [ ] **Step 5: 移行テストの古い検証を置き換える**

`echonet_floor_heater_migration.yml` で次のように変える。

- 「Check retired switch file」の `stat` タスクと `homeassistant_switches_file` の register を消す。
- 「Read configurations」に `homeassistant_switches_raw: "{{ lookup('file', '../files/switches.yaml') }}"` を加える。
- assert の `- not homeassistant_switches_file.stat.exists` を次の 2 行に置き換える。
  - `- "'switch.living_room_floor_heating' not in homeassistant_switches_raw"`
  - `- "'switch.study_floor_heating' not in homeassistant_switches_raw"`
- assert の `- "'switch: !include switches.yaml' not in homeassistant_configuration_raw"` と `- "'switches.yaml' not in homeassistant_role_vars_raw"` を消す。

- [ ] **Step 6: 移行テストが通ることを確かめる**

Run: `uv run --with ansible-core ansible-playbook -i localhost, roles/homeassistant/tests/echonet_floor_heater_migration.yml`
Expected: `failed=0`、終了コード 0。この時点では「Verify floor heating automation」などは旧 ID のままで通る。

- [ ] **Step 7: コミット**

```bash
git add roles/homeassistant/files/switches.yaml roles/homeassistant/templates/configuration.yaml.j2 roles/homeassistant/vars/main.yml roles/homeassistant/tests/echonet_floor_heater_migration.yml tests/test_homeassistant_floor_heater_sync.py
git commit -m "feat(homeassistant): group the two south floor heater zones"
```

### Task 2: 南面の参照を group に置き換える

**Files:**
- Modify: `roles/homeassistant/files/scripts.yaml` (`darken_living_room`)
- Modify: `roles/homeassistant/files/automations-living-room-climates.yaml` (`automation.living_room_toggle_ac_heat`、`automation.living_room_sync_floor_heater_operation_status`、`automation.living_room_toggle_floor_heating`)
- Modify: `roles/homeassistant/files/alexa.yaml` (`include_entities` と `entity_config`)
- Modify: `roles/homeassistant/tests/echonet_floor_heater_migration.yml` (`floor_heater_operation_status_entities` と Alexa の assert)
- Modify: `roles/homeassistant/tests/floor_heater_operation_status_sync.yml` (南の ID 6 か所)
- Test: `tests/test_homeassistant_floor_heater_sync.py`

**Interfaces:**
- Consumes: Task 1 の `switch.living_room_floor_heater_south`

- [ ] **Step 1: 失敗するテストを書く**

`tests/test_homeassistant_floor_heater_sync.py` で `SOUTH = "switch.living_room_floor_heater_south"` に変え、次のクラスを加える。

```python
OLD_SOUTH = "switch.living_room_floor_heater_south_operation_status"


class HomeAssistantLoader(yaml.SafeLoader):
    """Load Home Assistant YAML, keeping !secret values as their names."""


HomeAssistantLoader.add_constructor(
    "!secret", lambda loader, node: loader.construct_scalar(node)
)


class FloorHeaterSouthReferenceTest(unittest.TestCase):
    def test_no_file_refers_to_a_single_south_zone(self):
        for path in sorted(FILES.glob("*.yaml")):
            if path.name == "switches.yaml":
                continue
            with self.subTest(file=path.name):
                text = path.read_text()
                self.assertNotIn(OLD_SOUTH, text)
                self.assertNotIn("south_primary_operation_status", text)
                self.assertNotIn("south_secondary_operation_status", text)

    def test_alexa_exposes_south_group_with_name(self):
        alexa = yaml.load(
            (FILES / "alexa.yaml").read_text(), Loader=HomeAssistantLoader
        )
        smart_home = alexa["smart_home"]
        self.assertIn(SOUTH_GROUP, smart_home["filter"]["include_entities"])
        self.assertEqual(
            smart_home["entity_config"][SOUTH_GROUP]["name"], "リビングの床暖房"
        )
```

`alexa.yaml` は `client_id: !secret alexa_client_id` を含むので、`yaml.safe_load` では読めない。`HomeAssistantLoader` で `!secret` を文字列として読む。

- [ ] **Step 2: テストが失敗することを確かめる**

Run: `uv run --with pytest --with ansible-core pytest tests/test_homeassistant_floor_heater_sync.py -v`
Expected: `test_no_file_refers_to_a_single_south_zone` が `alexa.yaml`、`automations-living-room-climates.yaml`、`scripts.yaml` の subTest で FAIL。`test_alexa_exposes_south_group_with_name` が AssertionError で FAIL。`FloorHeaterSyncTest` の 4 テストは、automation の template が参照する旧 object_id が `states.switch` になく、StrictUndefined の `UndefinedError` で ERROR になる。

- [ ] **Step 3: Ansible テストの期待値を group に変える**

`echonet_floor_heater_migration.yml` の `floor_heater_operation_status_entities` の 1 要素目と、Alexa の assert `"'switch.living_room_floor_heater_south_operation_status' in homeassistant_alexa_raw"` を `switch.living_room_floor_heater_south` に変える。同じ assert に `- "'switch.living_room_floor_heater_south_operation_status' not in homeassistant_alexa_raw"` を加える (group の ID は旧 ID の部分文字列なので、`in` だけでは旧 ID が残っても通ってしまう)。`floor_heater_operation_status_sync.yml` の南の ID 6 か所を group に変える。

- [ ] **Step 4: Ansible テストが失敗することを確かめる**

Run: `uv run --with ansible-core ansible-playbook -i localhost, roles/homeassistant/tests/echonet_floor_heater_migration.yml; uv run --with ansible-core ansible-playbook -i localhost, roles/homeassistant/tests/floor_heater_operation_status_sync.yml`
Expected: どちらも assert が `failed=1` で失敗する。

- [ ] **Step 5: 設定ファイルの旧 ID を group に置き換える**

`scripts.yaml`、`automations-living-room-climates.yaml`、`alexa.yaml` の `switch.living_room_floor_heater_south_operation_status` をすべて `switch.living_room_floor_heater_south` に置き換える。同期オートメーションの template 条件内の `states.switch.living_room_floor_heater_south_operation_status` も `states.switch.living_room_floor_heater_south` になる。Alexa の `include_entities` は既存の並びのまま同じ位置で置き換える。

- [ ] **Step 6: すべてのテストが通ることを確かめる**

Run: `uv run --with pytest --with ansible-core pytest tests` と、Step 4 の 2 つのプレイブック
Expected: pytest はすべて PASS、プレイブックはどちらも `failed=0`。

- [ ] **Step 7: pre-commit を通す**

Run: `uvx --with pre-commit-uv==4.3.0 pre-commit@4.6.2 run --all-files --show-diff-on-failure`
Expected: すべて Passed。フックが整形したファイルがあれば stage して次のコミットに含める。

- [ ] **Step 8: コミット**

```bash
git add roles/homeassistant/files/scripts.yaml roles/homeassistant/files/automations-living-room-climates.yaml roles/homeassistant/files/alexa.yaml roles/homeassistant/tests/echonet_floor_heater_migration.yml roles/homeassistant/tests/floor_heater_operation_status_sync.yml tests/test_homeassistant_floor_heater_sync.py
git commit -m "fix(homeassistant): turn off both south floor heater zones"
```

### Task 3: 登録情報を書き換えてデプロイし、実機で確かめる

この Task はライブの HA と fox を変える。各ステップの前にユーザーの了承を得る。昼間に、ユーザーがリモコンを見られるときに行う。

**Files:** なし (ライブの HA 登録情報、ダッシュボード、fox へのデプロイ)

**Interfaces:**
- Consumes: Task 1 と Task 2 のブランチの内容

- [ ] **Step 1: 書き換え対象の一覧を取る**

Run: `mcporter call home-assistant.ha_get_device device_id=a3adcc934b10735c50d611475e431d42 --output json 2>&1 | cat` (01) と `mcporter call home-assistant.ha_get_device device_id=a8c11704e57328ee348d537952fa9762 --output json 2>&1 | cat` (02)
Expected: 01 の配下が `*.living_room_floor_heater_south_*`、02 の配下が `*.living_room_floor_heater_2_*` で、無効なものも含めてそれぞれ列挙される。一覧を記録する。

- [ ] **Step 2: デバイス名を変える**

`mcporter call home-assistant.ha_set_device device_id=a3adcc934b10735c50d611475e431d42 name="Floor Heater South Primary"` と、`device_id=a8c11704e57328ee348d537952fa9762 name="Floor Heater South Secondary"`。
Expected: どちらも `success: true`。

- [ ] **Step 3: エンティティ ID を変える**

Step 1 の一覧の各エンティティに `mcporter call home-assistant.ha_set_entity entity_id=<旧ID> new_entity_id=<新ID>` を実行する。新 ID は Global Constraints の接頭辞の置き換えで決める (例: `select.living_room_floor_heater_2_installation_location` は `select.living_room_floor_heater_south_secondary_installation_location`)。
Expected: すべて `success: true`。`mcporter call home-assistant.ha_search query=floor_heater_2` のエンティティが 0 件、`query=floor_heater_south_primary` と `query=floor_heater_south_secondary` がそれぞれ Step 1 と同じ件数。

- [ ] **Step 4: 適用内容を確認する (check)**

Run (worktree から): `direnv exec /Volumes/ExternalHD/git/ansible-playbooks ansible-playbook home-primary.yml --tags homeassistant_configuration,homeassistant_automation --check --diff`
Expected: 終了コード 0。変わるのは `configuration.yaml`、`switches.yaml`、`alexa.yaml`、`scripts.yaml`、`automations-living-room-climates.yaml` だけ。他の変更が出たらユーザーに見せてから進む。

- [ ] **Step 5: 適用する**

Run: Step 4 のコマンドから `--check --diff` を外したもの。
Expected: 終了コード 0、`Restart Home Assistant` ハンドラーが動く。続けて `mcporter call home-assistant.ha_call_service domain=automation service=reload` と `domain=script service=reload` を実行する。HA の起動には最大 5 分ほどかかる。

- [ ] **Step 6: group の状態を確かめる**

Run: `mcporter call home-assistant.ha_eval_template template='{{ states("switch.living_room_floor_heater_south") }} {{ state_attr("switch.living_room_floor_heater_south", "entity_id") }}'`
Expected: 状態が `on` か `off` (`unavailable` ではない)。属性 `entity_id` が Global Constraints の 2 メンバー。

- [ ] **Step 7: ダッシュボードのタイルを group に変える**

`mcporter call home-assistant.ha_config_get_dashboard entity_id=switch.living_room_floor_heater_south_primary_operation_status` で、ID 変更に追随したタイルを探す (変更前は `dashboard-climate` に 1 枚、`lovelace` に 2 枚)。見つかったタイルの `entity` を `ha_config_set_dashboard` の `python_transform` で `switch.living_room_floor_heater_south` に変える。`url_path=default` も検索する。
Expected: 同じ検索で `match_count` が 0、`entity_id=switch.living_room_floor_heater_south` の検索で 3 件。

- [ ] **Step 8: 実機で確かめる**

ユーザーにリモコンを見てもらい、`switch.living_room_floor_heater_south` を `switch.turn_off` する。そのあと `switch.turn_on` で戻すかはユーザーに聞く。
Expected: 01 と 02 の両方が INF で 0x31 を返し、ユーザーが南面の消灯を確認する。北は 10 秒後に同期で消える。

- [ ] **Step 9: 結果を報告する**

ブランチの push と PR 作成は、ユーザーの指示を待ってから別々のコマンドで行う。マージ時に spec と plan を `docs/superpowers/archive/` に移す。
