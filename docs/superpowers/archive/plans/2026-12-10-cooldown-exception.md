# サプライチェーンのクールダウンの緊急例外 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** ベンダーの公式な即時更新の告知を証拠にクールダウンを外せるようにし、Pullfrog に経過時間を確かめさせ、Node.js を修正版に上げる。

**Architecture:** ルールは chezmoi の common-standards に一か所だけ書き、各リポジトリの AGENTS.md からは人が判断するクールダウンの文を消す。ansible-playbooks の `aged_release` は、inventory の `supply_chain_cooldown_exceptions` に載ったソースとバージョンの組だけを、経過時間を見ずに aged とみなす。Pullfrog はレビュー指示で公開時刻を確かめる。

**Tech Stack:** Python 3（ansible-core の lookup plugin、pytest）、Ansible inventory（YAML）、Markdown、Pullfrog CLI（`npx -y pullfrog@0.1.152`）。

**Spec:** `docs/superpowers/archive/specs/2026-12-10-cooldown-exception-design.md`

## Global Constraints

- クールダウンは公開から 96 時間（4 日）。ansible-playbooks では `supply_chain_cooldown_days: 4`。
- 例外の要素のキーは `evidence`、`source`、`version` の 3 つ（最終レビュー後に `until` を足して 4 つにした。進捗台帳の Final: Ruling を参照）。`source` は lookup の `_terms` と、`version` はタグ名と完全一致で比べる。`evidence` は `https://` で始まる。
- github-commit を `source` に書いた要素があれば lookup は失敗する。
- 例外で採用したときは Display の warning に `source`、`version`、`evidence` を出す。
- 即時更新の明示とは "update now" や "upgrade immediately" のような文言で、「X で修正」とだけ書いたアドバイザリや GHSA は数えない。
- Pullfrog が証拠として見てよいのは、PR 本文と、リポジトリのコラボレーターが PR コメントに貼った URL だけ。
- public リポジトリの AGENTS.md は、メンテナのローカルファイル（common-standards など）を参照しない。
- コミットメッセージは英語の Conventional Commits。コードコメントは英語。
- push、PR の作成、`configure.sh` の実行、プレイブックの実行は、ユーザーの確認を取ってから行う。プレイブックはユーザーが実行する。
- Node.js 24 の修正版のイメージタグは `24.24.0-bookworm-slim`。証拠の URL は `https://nodejs.org/en/blog/vulnerability/december-2026-security-releases`。

## Review Focus

- 例外のバージョンが lookup の `pattern` に合わないとき、例外は効かず、通常の候補が選ばれる（Task 1 の `test_select_exempt_version_still_needs_the_pattern`）。
- 例外のキーの綴り違い（`verison` など）や `http://` の証拠を黙って無視せず、lookup が失敗する（Task 1 の `test_parse_exceptions_rejects_malformed_entries`）。
- 同じ term を、例外があるときとないときで引いた結果が、run のキャッシュで混ざらない（Task 1 の `test_exceptions_are_part_of_the_cache_key`）。
- 例外のバージョンより新しい aged な候補が現れたら、そちらが選ばれる（Task 1 の `test_select_prefers_a_newer_aged_version_over_the_exempt_one`）。
- inventory に書いた実際の例外の要素が、lookup の検証を通る（Task 2 の `test_inventory_cooldown_exceptions_are_valid`）。

---

### Task 1: `aged_release` が例外のバージョンを aged とみなす

**Files:**
- Modify: `plugins/lookup/aged_release.py`（`DOCUMENTATION`、`select`、`_oci`、`_release`、`_tag`、`_aged_tag`、`resolve`、`LookupModule.run`）
- Test: `tests/test_aged_release.py`

**Interfaces:**
- Produces:
  - `parse_exceptions(entries: object, term: str) -> tuple[dict[str, str], ...]`: リスト全体を検証し、`source == term` の要素を返す。`entries` が `None` なら空のタプル。リストでない、要素が dict でない、キーがちょうど `{"evidence", "source", "version"}` でない、値が str でない、`evidence` が `https://` で始まらないときは `AnsibleLookupError`。`term` が `github-commit:` で始まり、該当する要素があれば `AnsibleLookupError`（メッセージに `github-commit` を含む）。
  - `select(candidates, pattern, days, now, exempt: frozenset[str] = frozenset()) -> dict`
  - `resolve(term, *, ..., exempt: frozenset[str] = frozenset()) -> dict`
  - `LookupModule.run` は `variables.get("supply_chain_cooldown_exceptions")` を読む。

- [ ] **Step 1: 失敗するテストを書く**

`tests/test_aged_release.py` の末尾に足す。

```python
EXCEPTION = {
    "evidence": "https://example.com/advisory",
    "source": "oci:docker.io/library/node",
    "version": "24.24.0-bookworm-slim",
}
NODE_PATTERN = r"^24\.\d+\.\d+-bookworm-slim$"


def test_select_takes_an_exempt_version_before_the_cooldown():
    candidates = [
        {"version": "1.2.0", "published": ago(0)},
        {"version": "1.1.0", "published": ago(5)},
    ]
    chosen = aged_release.select(
        candidates, aged_release.DEFAULT_PATTERN, 4, NOW, frozenset({"1.2.0"})
    )
    assert chosen["version"] == "1.2.0"


def test_select_prefers_a_newer_aged_version_over_the_exempt_one():
    candidates = [
        {"version": "1.3.0", "published": ago(5)},
        {"version": "1.2.0", "published": ago(9)},
    ]
    chosen = aged_release.select(
        candidates, aged_release.DEFAULT_PATTERN, 4, NOW, frozenset({"1.2.0"})
    )
    assert chosen["version"] == "1.3.0"


def test_select_exempt_version_still_needs_the_pattern():
    candidates = [
        {"version": "2.0.0-beta", "published": ago(0)},
        {"version": "1.9.0", "published": ago(10)},
    ]
    chosen = aged_release.select(
        candidates, r"^\d+\.\d+\.\d+$", 4, NOW, frozenset({"2.0.0-beta"})
    )
    assert chosen["version"] == "1.9.0"


def node_run():
    tags = ["24.23.0-bookworm-slim", "24.24.0-bookworm-slim"]
    return FakeRun(
        {
            "skopeo list-tags docker://docker.io/library/node": {"Tags": tags},
            inspect("docker.io/library/node:24.24.0-bookworm-slim"): {
                "Created": iso(0),
                "Digest": "sha256:new",
            },
            inspect("docker.io/library/node:24.23.0-bookworm-slim"): {
                "Created": iso(30),
                "Digest": "sha256:old",
            },
            hub("library", "node", "24.23.0-bookworm-slim"): {
                "digest": "sha256:old",
                "tag_last_pushed": iso(30),
            },
        }
    )


def test_oci_takes_an_exempt_tag_without_its_push_time():
    # The table has no Docker Hub entry for the exempt tag, so reading its
    # push time fails the test.
    result = resolve(
        "oci:docker.io/library/node",
        node_run(),
        pattern=NODE_PATTERN,
        exempt=frozenset({"24.24.0-bookworm-slim"}),
    )
    assert result == {
        "version": "24.24.0-bookworm-slim",
        "ref": "docker.io/library/node:24.24.0-bookworm-slim@sha256:new",
    }


def test_oci_without_exception_keeps_the_cooldown():
    run = node_run()
    run.table[hub("library", "node", "24.24.0-bookworm-slim")] = {
        "digest": "sha256:new",
        "tag_last_pushed": iso(0),
    }
    result = resolve("oci:docker.io/library/node", run, pattern=NODE_PATTERN)
    assert result["version"] == "24.23.0-bookworm-slim"


def test_release_takes_an_exempt_tag_before_the_cooldown():
    run = FakeRun({RELEASES: [[release("v1.1.0", 0), release("v1.0.0", 30)]]})
    result = resolve("github-release:o/r", run, exempt=frozenset({"v1.1.0"}))
    assert result["version"] == "v1.1.0"


def test_tag_takes_an_exempt_tag_without_the_branch_checks():
    # No compare entry exists for s11, so checking its branch fails the test.
    run = tag_run(
        {"v1.1.0": "s11", "v1.0.0": "s10"},
        {"v1.1.0": 0, "v1.0.0": 30},
        {"s10": "ahead"},
    )
    result = resolve("github-tag:o/r", run, exempt=frozenset({"v1.1.0"}))
    assert result == {"version": "v1.1.0", "commit": "s11"}


def test_tag_takes_an_exempt_tag_without_a_release():
    run = tag_run({"v1.1.0": "s11", "v1.0.0": "s10"}, {"v1.0.0": 30}, {"s10": "ahead"})
    result = resolve("github-tag:o/r", run, exempt=frozenset({"v1.1.0"}))
    assert result == {"version": "v1.1.0", "commit": "s11"}


def test_parse_exceptions_returns_the_entries_for_the_term():
    other = dict(EXCEPTION, source="oci:docker.io/library/python")
    assert aged_release.parse_exceptions(
        [EXCEPTION, other], "oci:docker.io/library/node"
    ) == (EXCEPTION,)
    assert aged_release.parse_exceptions(None, "oci:docker.io/library/node") == ()


@pytest.mark.parametrize(
    "entries",
    [
        EXCEPTION,
        ["24.24.0"],
        [{"evidence": EXCEPTION["evidence"], "source": EXCEPTION["source"], "verison": "x"}],
        [dict(EXCEPTION, note="extra")],
        [dict(EXCEPTION, version=24)],
        [dict(EXCEPTION, evidence="http://example.com/advisory")],
    ],
)
def test_parse_exceptions_rejects_malformed_entries(entries):
    with pytest.raises(AnsibleLookupError, match="supply_chain_cooldown_exceptions"):
        aged_release.parse_exceptions(entries, "oci:docker.io/library/node")


def test_parse_exceptions_rejects_commits():
    entry = dict(EXCEPTION, source="github-commit:o/r", version="abc")
    with pytest.raises(AnsibleLookupError, match="github-commit"):
        aged_release.parse_exceptions([entry], "github-commit:o/r")


def lookup_node(monkeypatch, tmp_path, run, exceptions):
    monkeypatch.setattr(aged_release, "_run", run)
    monkeypatch.setattr(aged_release, "_fetch", run)
    monkeypatch.setattr(aged_release, "_now", lambda: NOW)
    monkeypatch.setattr(aged_release, "_cache_path", lambda: tmp_path / "cache.json")
    variables = {
        "supply_chain_cooldown_days": 4,
        "supply_chain_cooldown_exceptions": exceptions,
    }
    return aged_release.LookupModule().run(
        ["oci:docker.io/library/node"], variables, pattern=NODE_PATTERN
    )


def test_lookup_warns_when_an_exception_picks_the_version(monkeypatch, tmp_path):
    warnings = []
    monkeypatch.setattr(aged_release._display, "warning", warnings.append)
    aged_release._CACHE.clear()
    result = lookup_node(monkeypatch, tmp_path, node_run(), [EXCEPTION])
    assert result[0]["version"] == "24.24.0-bookworm-slim"
    assert len(warnings) == 1
    for value in EXCEPTION.values():
        assert value in warnings[0]


def test_exceptions_are_part_of_the_cache_key(monkeypatch, tmp_path):
    run = node_run()
    run.table[hub("library", "node", "24.24.0-bookworm-slim")] = {
        "digest": "sha256:new",
        "tag_last_pushed": iso(0),
    }
    aged_release._CACHE.clear()
    with_exception = lookup_node(monkeypatch, tmp_path, run, [EXCEPTION])
    without = lookup_node(monkeypatch, tmp_path, run, [])
    assert with_exception[0]["version"] == "24.24.0-bookworm-slim"
    assert without[0]["version"] == "24.23.0-bookworm-slim"
```

- [ ] **Step 2: テストが失敗することを確かめる**

Run: `uv run --with pytest --with ansible-core pytest tests/test_aged_release.py -k "exempt or exception" -v`
Expected: FAIL。`select()` と `resolve()` は `exempt` を受け取らないので `TypeError: ... unexpected keyword argument 'exempt'`、`parse_exceptions` は `AttributeError: module 'aged_release' has no attribute 'parse_exceptions'`。

- [ ] **Step 3: `parse_exceptions` と `exempt` を実装する**

`select` は、`version in exempt` の候補を経過時間を見ずに aged とみなす。`_oci` は、`tag in exempt` なら inspect の後に `pushed` も `Created` も見ずに返す。`_release` は `select` に `exempt` を渡す。`_tag` は `days > 0` のとき `_aged_tag` に `exempt` を渡し、`_aged_tag` はループの先頭で `name in exempt` なら release と branch の確認をせずに返す。`resolve` はキーワード引数 `exempt` を各関数に渡す。

`LookupModule.run` は term ごとに `parse_exceptions(variables.get("supply_chain_cooldown_exceptions"), term)` を呼び、`exempt = frozenset(e["version"] for e in entries)` を作る。キャッシュのキーの末尾に `tuple(sorted(exempt))` を足す。`days > 0` で結果の `version` が `exempt` に入っていれば、`_display.warning` を 1 回呼ぶ。メッセージには term、version、その要素の evidence を入れる。`parse_exceptions` のエラーメッセージは `aged_release: supply_chain_cooldown_exceptions: ` で始める（github-commit の拒否も同じ接頭辞にする）。

`DOCUMENTATION` の `description` に、`supply_chain_cooldown_exceptions` の要素のキー、完全一致の比較、warning、github-commit で失敗することを書いた項目を足す。

- [ ] **Step 4: テストが通ることを確かめる**

Run: `uv run --with pytest --with ansible-core pytest tests/test_aged_release.py -v`
Expected: PASS（既存のテスト、`test_documentation_is_valid_yaml` も含めて全件）

- [ ] **Step 5: lint を通す**

Run: `git add plugins/lookup/aged_release.py tests/test_aged_release.py && uvx --with pre-commit-uv==4.3.0 pre-commit@4.6.2 run --files plugins/lookup/aged_release.py tests/test_aged_release.py --show-diff-on-failure`
Expected: すべて Passed。basedpyright や ruff の指摘は抑制せずに直す。

- [ ] **Step 6: コミットする**

```bash
git add plugins/lookup/aged_release.py tests/test_aged_release.py
git commit -m "feat(aged_release): adopt listed versions before the cooldown"
```

### Task 2: inventory の例外リストと AGENTS.md（ansible-playbooks）

**Files:**
- Modify: `inventory/group_vars/all/site.yml`（`supply_chain_cooldown_environment` の後）
- Modify: `AGENTS.md`（Update Policy の `aged_release` の項目の後、Variables の共有値の一覧）
- Test: `tests/test_aged_release.py`

**Interfaces:**
- Consumes: Task 1 の `parse_exceptions(entries, term)`

- [ ] **Step 1: 失敗するテストを書く**

```python
def test_inventory_cooldown_exceptions_are_valid():
    site = pathlib.Path(__file__).resolve().parents[1] / "inventory/group_vars/all/site.yml"
    entries = yaml.safe_load(site.read_text())["supply_chain_cooldown_exceptions"]
    assert isinstance(entries, list)
    for entry in entries:
        assert aged_release.parse_exceptions(entries, entry["source"])
```

- [ ] **Step 2: テストが失敗することを確かめる**

Run: `uv run --with pytest --with ansible-core pytest tests/test_aged_release.py::test_inventory_cooldown_exceptions_are_valid -v`
Expected: FAIL with `KeyError: 'supply_chain_cooldown_exceptions'`

- [ ] **Step 3: `site.yml` に例外リストを足す**

コメントで、要素はベンダーが即時更新を求めた修正版だけに使うこと、`evidence` に告知の URL を書くこと、例外のバージョンが 4 日を過ぎたら次に触るときに消してよいことを書く。値は次のとおり。

```yaml
supply_chain_cooldown_exceptions:
  - evidence: https://nodejs.org/en/blog/vulnerability/december-2026-security-releases
    source: oci:docker.io/library/node
    version: 24.24.0-bookworm-slim
```

- [ ] **Step 4: テストが通ることを確かめる**

Run: `uv run --with pytest --with ansible-core pytest tests -q`
Expected: PASS（全件）

- [ ] **Step 5: AGENTS.md を更新する**

Update Policy の `aged_release` の項目の後に 1 項目足す。中身は、ベンダーが公式に修正版への即時更新を求めたときだけ `supply_chain_cooldown_exceptions` に `source`、`version`、`evidence` を足してよいこと、lookup はそのバージョンだけを経過時間を見ずに採用すること、そのバージョンが 4 日を過ぎたら要素を消してよいこと。Variables の共有値の一覧に `supply_chain_cooldown_exceptions` を、アルファベット順で `supply_chain_cooldown_environment` の後に足す。

- [ ] **Step 6: lint を通す**

Run: `git add -A inventory/group_vars/all/site.yml AGENTS.md tests/test_aged_release.py && uvx --with pre-commit-uv==4.3.0 pre-commit@4.6.2 run --all-files --show-diff-on-failure`
Expected: すべて Passed

- [ ] **Step 7: コミットする**

```bash
git add inventory/group_vars/all/site.yml AGENTS.md tests/test_aged_release.py
git commit -m "feat: exempt Node.js 24.24.0 from the cooldown for the December 2026 security release"
```

### Task 3: common-standards と github-config スキル（chezmoi）

作業場所は `~/git/chezmoi` の main。始める前に `~/git/chezmoi/AGENTS.md` を読む。1 コミットにする。

**Files:**
- Modify: `.chezmoitemplates/rules/common-standards.md`（新しい `## Dependency Cooldown Standards` 節。`## Configuration Management Standards` の前に置く）
- Modify: `dot_agents/skills/github-config/SKILL.md:17`

- [ ] **Step 1: common-standards に節を足す**

英語で、段落は改行しない。中身は設計書の「1. common-standards のルール」の 4 項目どおり。96 時間、リポジトリやツールがもっと長い値を強制していればその値、公式の範囲（ベンダー自身のセキュリティアドバイザリ、リリースノート、ブログ、公式アカウントの投稿）、即時更新の明示の定義と「X で修正」だけのアドバイザリは数えないこと、名指しの修正版だけ、証拠の URL をコミットか PR 本文に書くこと、エージェントが見つけた証拠は採用前にユーザーに見せること。

- [ ] **Step 2: github-config スキルを直す**

17 行目の「the Pullfrog review in a public repository, or `dependabot-review` in a private one, is the only check before it merges」に、Pullfrog のレビューが公開から 96 時間未満のバージョンを、ベンダーが即時更新を明示した証拠なしには承認しないことを書き足す。`dependabot-review` には足さない。

- [ ] **Step 3: 反映して確かめる**

Run: `chezmoi --no-pager diff ~/.agents/rules/common-standards.md ~/.agents/skills/github-config/SKILL.md`
Expected: Step 1 と Step 2 の差分だけが出る。
Run: `chezmoi apply ~/.agents/rules/common-standards.md ~/.agents/skills/github-config/SKILL.md && rg -n "Dependency Cooldown Standards" ~/.agents/rules/common-standards.md`
Expected: 見出しの行が 1 件出る。

- [ ] **Step 4: pre-commit を通してコミットする**

Run: `git add .chezmoitemplates/rules/common-standards.md dot_agents/skills/github-config/SKILL.md && uvx pre-commit run --all-files && uv run python -m unittest discover -s tests`
Expected: pre-commit はすべて Passed、unittest は OK

```bash
git add .chezmoitemplates/rules/common-standards.md dot_agents/skills/github-config/SKILL.md
git commit -m "docs: allow skipping the dependency cooldown when the vendor asks to update now"
```

### Task 4: Pullfrog のレビュー指示と actions の AGENTS.md（actions）

作業場所は `~/git/actions` の main。1 コミットにする。

**Files:**
- Modify: `pullfrog/review-instructions.md`（`When unsure, do not approve.` の前に足す）
- Modify: `AGENTS.md:9`

- [ ] **Step 1: レビュー指示に規則を足す**

英語で、設計書の「4. Pullfrog のレビュー指示」の 6 項目どおり書く。経過時間の規則が既存の「Approve only patch or minor updates ...」に加わる条件であることが読めるようにする。公開時刻の取り方（npm の `time`、PyPI の最も早い `upload_time_iso_8601`、Release の `published_at`、Docker Hub の `last_updated`）、96 時間未満と時刻不明は承認しないこと、変更を求めるときは公開時刻と 96 時間を過ぎる時刻を書くこと、例外の条件、証拠として見てよい範囲、証拠の URL と文言を引用すること。

- [ ] **Step 2: AGENTS.md の 9 行目を直す**

「to a release at least 96 hours old」を消し、Dependabot が上げないので手で上げることだけを残す。

- [ ] **Step 3: 検証する**

Run: `uvx pre-commit run --all-files && for t in tests/test_*.sh; do "$t" || exit 1; done`
Expected: pre-commit はすべて Passed、テストはすべて成功（`test_pullfrog_configure.sh` を含む）

- [ ] **Step 4: コミットする**

```bash
git add pullfrog/review-instructions.md AGENTS.md
git commit -m "feat(pullfrog): reject releases younger than 96 hours without an update-now notice"
```

### Task 5: 各リポジトリの AGENTS.md から人が判断するクールダウンの文を消す

リポジトリごとに main で 1 コミットにする。消す範囲と残す範囲は設計書の「2. 各リポジトリの AGENTS.md」の表どおり。common-standards は参照しない。

**Files:**
- Modify: `~/git/enecoq-data-fetcher/AGENTS.md:25`（「a new dependency or version must be at least 96 hours old, actively maintained, and free of known vulnerabilities」の 96 時間の部分。手で確かめる理由の書き出し「Aikido Safe Chain cannot enforce a minimum package age for Python, so check it by hand」も合わせて直す）
- Modify: `~/git/gnucash-quick-expense/AGENTS.md:25`（「at least 96 hours old」）
- Modify: `~/git/teslamate/AGENTS.md:7`（「Keep the cooldown settings below.」のような、設定を保たせる 1 文にする）
- Modify: `~/git/textlint-config-rewse/AGENTS.md:29`（「avoid versions published less than 96 hours ago」）
- Modify: `~/git/textlint-rule-ja-space-around-phrase/AGENTS.md:40`（「Use the same 96-hour threshold when choosing a version to add or update locally.」）

- [ ] **Step 1: 5 つの AGENTS.md を直す**

`exclude-newer` を保つこと、Safe Chain の `SAFE_CHAIN_MINIMUM_PACKAGE_AGE_HOURS: 96`、Hex と npm の設定の表、teslamate の 14 行目は残す。保守されていることと既知の脆弱性がないことの確認は、クールダウンではないので残す。

- [ ] **Step 2: 残した文を確かめる**

Run: `rg -n "96|cooldown|exclude-newer|min-release-age" ~/git/{enecoq-data-fetcher,gnucash-quick-expense,teslamate,textlint-config-rewse,textlint-rule-ja-space-around-phrase}/AGENTS.md`
Expected: 出てくるのは設定を保たせる文と Safe Chain の設定の文だけ。「avoid」「at least 96 hours old」「Do not adopt a release」は出ない。

- [ ] **Step 3: 各リポジトリで pre-commit を通す**

Run: teslamate 以外の 4 リポジトリで `uvx pre-commit run --files AGENTS.md`
Expected: すべて Passed（teslamate には `.pre-commit-config.yaml` がない）

- [ ] **Step 4: リポジトリごとにコミットする**

```bash
git add AGENTS.md
git commit -m "docs: drop the manual cooldown rule in favor of the enforced settings"
```

### Task 6: push、PR、Pullfrog 設定の反映

- [ ] **Step 1: ユーザーに push の確認を取る**

対象は chezmoi、actions、Task 5 の 5 リポジトリの main への push と、ansible-playbooks の `feat/cooldown-exception` の push。

- [ ] **Step 2: main への push**

Run: 各リポジトリで `git push`
Expected: 成功し、`gh run list --limit 3 | cat` の CI が緑。

- [ ] **Step 3: Pullfrog の設定を反映する**

ユーザーの確認を取ってから実行する。
Run: `~/git/actions/pullfrog/configure.sh`
Expected: 終了コード 0。`npx -y pullfrog@0.1.152 config get prompts.review --repo rewse/actions | cat` に Task 4 の規則が出る。

- [ ] **Step 4: ansible-playbooks の設計書と計画をアーカイブして PR を作る**

`docs/superpowers/specs/2026-12-10-cooldown-exception-design.md` と `docs/superpowers/plans/2026-12-10-cooldown-exception.md` を `docs/superpowers/archive/specs/` と `docs/superpowers/archive/plans/` に `git mv` してコミットし、push して PR を作る。PR のタイトルは `feat(aged_release): exempt vendor-urgent fixes from the cooldown`。本文には証拠の URL を書く。

- [ ] **Step 5: マージを確かめる**

Pullfrog が自動マージしなければ、ユーザーにマージを頼む。

### Task 7: Node.js を上げる

Task 6 で ansible-playbooks の PR がマージされてから行う。プレイブックは 1Password を使うので、ユーザーが実行する。

- [ ] **Step 1: ユーザーにプレイブックの実行を頼む**

```bash
cd ~/git/ansible-playbooks && git switch main && git pull
ansible-playbook darwin-personal.yml --tags darwin_upgrade
ansible-playbook darwin-business.yml --tags darwin_upgrade
ansible-playbook home-primary.yml --tags ubuntu_upgrade,drivelens_web
ansible-playbook home-secondary.yml --tags ubuntu_upgrade
ansible-playbook cloud-workstation.yml --tags ubuntu_upgrade
```

`drivelens_web` の実行では、例外で採用したことを示す warning が出る。

- [ ] **Step 2: バージョンを確かめる**

Run: Mac で `node -v`
Expected: `v26.15.0`
Run: Ubuntu の各ホストで `node -v`
Expected: `v24.24.0`

### Task 8: 例外を中身に固定する（PR #108 のレビュー後に追加）

設計書の「PR レビュー後の変更」を実装する。Task 1 と 2 の `frozenset` の `exempt` を、バージョンから中身への対応に置き換える。

**Files:**
- Modify: `plugins/lookup/aged_release.py`（`parse_exceptions`、`select`、`_oci`、`_release`、`_tag`、`_aged_tag`、`resolve`、`LookupModule.run`、`DOCUMENTATION`）
- Modify: `inventory/group_vars/all/site.yml`、`AGENTS.md`
- Test: `tests/test_aged_release.py`

**Interfaces:**
- Produces:
  - `parse_exceptions(entries: object, term: str, now: datetime) -> tuple[dict[str, str], ...]`: キーはちょうど `{"content", "evidence", "source", "until", "version"}`。`source` の種類が `oci`、`github-release`、`github-tag` でない要素、`content` が種類ごとの形式（oci と github-release は `^sha256:[0-9a-f]{64}$`、github-tag は `^[0-9a-f]{40}$`）でない要素、`until` が暦にない日付の要素は、term に関係なく `AnsibleLookupError`。
  - `select(candidates, pattern, days, now, exempt: Mapping[str, str] = {}) -> dict`: 候補の `content` が `exempt[version]` と一致したときだけ aged とみなす。
  - `resolve(term, *, ..., exempt: Mapping[str, str] = {}) -> dict`

- [ ] **Step 1: 失敗するテストを書く**

既存の例外のテストの `frozenset({...})` を `{version: content}` に置き換え、`EXCEPTION` に `"content": NEW_DIGEST`（`"sha256:" + "a" * 64`）を足し、`node_run()` の `24.24.0-bookworm-slim` の digest を `NEW_DIGEST` にする。次のテストを足す。

```python
def test_oci_keeps_the_cooldown_for_another_digest_under_the_exempt_tag():
    run = node_run()
    run.table[hub("library", "node", "24.24.0-bookworm-slim")] = {
        "digest": NEW_DIGEST,
        "tag_last_pushed": iso(0),
    }
    result = resolve(
        "oci:docker.io/library/node",
        run,
        pattern=NODE_PATTERN,
        exempt={"24.24.0-bookworm-slim": "sha256:" + "b" * 64},
    )
    assert result["version"] == "24.23.0-bookworm-slim"


def test_release_exception_needs_the_asset_digest():
    asset = {"name": "a.js", "digest": NEW_DIGEST, "updated_at": iso(0),
             "browser_download_url": "https://example.com/a.js"}
    old = dict(asset, digest="sha256:" + "c" * 64, updated_at=iso(30))
    run = FakeRun({RELEASES: [[release("v1.1.0", 0, assets=[asset]),
                               release("v1.0.0", 30, assets=[old])]]})
    exempt = {"v1.1.0": NEW_DIGEST}
    assert resolve("github-release:o/r", run, asset="a.js", exempt=exempt)["version"] == "v1.1.0"
    other = {"v1.1.0": "sha256:" + "b" * 64}
    assert resolve("github-release:o/r", run, asset="a.js", exempt=other)["version"] == "v1.0.0"
    assert resolve("github-release:o/r", run, exempt=exempt)["version"] == "v1.0.0"


def test_tag_keeps_the_cooldown_for_another_commit_under_the_exempt_tag():
    run = tag_run({"v1.1.0": "s11", "v1.0.0": "s10"}, {"v1.1.0": 0, "v1.0.0": 30}, {"s10": "ahead"})
    assert resolve("github-tag:o/r", run, exempt={"v1.1.0": "moved"})["version"] == "v1.0.0"


def test_tag_exception_keeps_the_expected_default_branch():
    run = tag_run({"v1.1.0": "s11"}, {"v1.1.0": 0}, {})
    with pytest.raises(AnsibleLookupError, match="default branch"):
        resolve("github-tag:o/r", run, branch="master", exempt={"v1.1.0": "s11"})


def test_tag_exception_keeps_the_prerelease_policy():
    run = tag_run({"v1.1.0": "s11", "v1.0.0": "s10"}, {}, {"s10": "ahead"})
    run.table[RELEASES] = [[release("v1.1.0", 0, prerelease=True), release("v1.0.0", 30)]]
    result = resolve("github-tag:o/r", run, prerelease=False, exempt={"v1.1.0": "s11"})
    assert result["version"] == "v1.0.0"
```

`test_parse_exceptions_rejects_malformed_entries` の引数に、`content` の欠けた要素、oci で `content="sha256:short"`、`source="github-tag:o/r"` で `content=NEW_DIGEST`、`until="2026-02-30"`、`source="foo:bar"` を足す。`test_parse_exceptions_rejects_commits` は、github-commit の要素を `oci:docker.io/library/node` の term で引いても失敗することを確かめる形に変える。

- [ ] **Step 2: テストが失敗することを確かめる**

Run: `uv run --with pytest --with ansible-core pytest tests/test_aged_release.py -q`
Expected: FAIL。新しいテストと `content` を足した既存のテストが落ちる。

- [ ] **Step 3: 実装する**

`_release` は候補に `"content": item.get("digest") if item else None` を持たせる。`_oci` は `exempt.get(tag) == meta["Digest"]` のときだけ返す。`_aged_tag` は、例外のタグの SHA が `exempt[name]` と一致し、`prerelease=false` のときにそのタグのリリースが prerelease でなければ、`_default_branch(repo, expected, run)` を通したうえで返す。キャッシュのキーは `tuple(sorted(exempt.items()))`。warning は「例外で解決したので経過時間を確かめていない」ことと `content`、`evidence`、`until` を出す。

- [ ] **Step 4: inventory と AGENTS.md を更新する**

Node.js の要素に `content: sha256:115c0283a4266dd3efe6c0cd3841738842d8fd66fb8b4fd2eebbaee2ff7d27b8` を足し、`evidence` を `https://x.com/nodejs/status/2130689676541309307` にする。AGENTS.md の項目に `content` を足す。

- [ ] **Step 5: 検証する**

Run: `uv run --with pytest --with ansible-core pytest tests -q && uvx --with pre-commit-uv==4.3.0 pre-commit@4.6.2 run --all-files`
Expected: テストはすべて通り（Darwin 専用のものは skip）、hooks はすべて Passed。

- [ ] **Step 6: コミットして push する**

```bash
git add -A plugins inventory AGENTS.md tests docs
git commit -m "fix(aged_release): pin cooldown exceptions to the approved content"
git push
```
