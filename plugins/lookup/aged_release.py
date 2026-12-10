"""Resolve the newest release that has survived the supply-chain cooldown."""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from datetime import UTC
from datetime import date
from datetime import datetime
from datetime import timedelta
from pathlib import Path
from types import MappingProxyType

from ansible.errors import AnsibleLookupError
from ansible.plugins.lookup import LookupBase
from ansible.utils.display import Display

DOCUMENTATION = r"""
name: aged_release
short_description: Resolve the newest release older than the supply-chain cooldown
description:
  - Returns the newest version of a container image, GitHub release, GitHub tag,
    or default-branch commit that was published at least O(days) days ago.
  - The result is pinned by content (image digest, asset sha256, or commit SHA)
    so a later re-push under the same name is not adopted.
  - Ages come from times the hosting service records, never from the image
    Created field or a committer date, which the publisher sets. An image is
    aged by its Docker Hub tag push time or its GitHub package version
    creation time, a commit by the push that put it on the default branch,
    and a release asset by the later of its release publication and its last
    upload. When no such time is available the lookup fails rather than fall
    back to a publisher's date.
  - A tag needs a release published at least O(days) days ago, and its
    current commit must already have been on the default branch O(days) days
    ago. GitHub records no time for creating, moving, or renaming a tag, so
    the release alone does not date the commit the tag points at now.
  - Results are cached for one ansible-playbook run in a C(run-*.json) file in
    C($XDG_STATE_HOME/aged_release), by default
    C(~/.local/state/aged_release). A run removes cache files untouched for
    longer than the cache lifetime of 12 hours when it creates its own.
  - A ghcr.io package version keeps its creation time when a tag is added to
    it, so an older image newly given a matching tag is aged from its build.
  - With O(days=0), for sources this account owns, the newest version is taken
    without asking for those times.
  - The variable C(supply_chain_cooldown_exceptions) lists versions to adopt
    before the cooldown, each as a dictionary with exactly the string keys
    C(content) (the approved image or release asset digest, or tag commit
    SHA), C(evidence) (an https URL of the vendor's update-now notice),
    C(source) (the term, compared exactly), C(until) (a YYYY-MM-DD date in UTC
    from whose start the entry no longer applies), and C(version) (the tag,
    compared exactly).
    A listed version at its listed content counts as aged whatever its age;
    other content under the same tag, and a release resolved without an
    asset, wait for the cooldown. A newer aged version is still preferred, a
    tag's commit still has to be on the current head of the expected default
    branch and meet the prerelease policy, and
    resolving through an exception logs a warning with its evidence. A
    malformed entry, or an entry for a source other than C(oci),
    C(github-release), or C(github-tag), fails the lookup.
  - Runs on the controller with C(skopeo) and C(gh). Ageing a ghcr.io image
    needs the read:packages scope on the gh token.
options:
  _terms:
    description: One source, prefixed with oci:, github-release:, github-tag:, or github-commit:.
    required: true
  pattern:
    description: Regular expression a tag must match.
    default: '^v?\d+(\.\d+)+$'
  days:
    description: Minimum age in days. Defaults to supply_chain_cooldown_days.
    type: int
  platform:
    description: Image platform for oci:, such as linux/arm64.
  asset:
    description: Release asset name for github-release:; {version} expands to the tag.
  branch:
    description:
      - "Default branch that github-tag: and github-commit: expect the
        repository to have. The lookup fails when GitHub reports another one,
        since a commit aged on a side branch would count as aged on the default
        branch once that side branch becomes the default."
      - "Rejected for oci: and github-release:, which follow no branch."
  prerelease:
    description:
      - "For github-tag:, whether a release marked prerelease dates its tag.
        With false, a tag whose release is a prerelease is never taken, even
        when its name looks like a stable version."
      - "Rejected for the other sources."
    type: bool
    default: true
  message:
    description:
      - Regular expression for github-commit: that the commit subject must match.
      - The newest aged commit whose subject matches is returned, with the first
        group as its version.
"""

RETURN = r"""
_raw:
  description: A dictionary per term; keys depend on the source type.
  type: list
  elements: dict
"""

DEFAULT_PATTERN = r"^v?\d+(\.\d+)+$"
# Maps an exempt version to the content (digest or commit SHA) it must have.
_NO_EXEMPT: Mapping[str, str] = MappingProxyType({})

_CACHE: dict[tuple, dict] = {}
# Entries older than this are ignored, so a reused process group id cannot
# serve a result from an earlier run.
_CACHE_TTL = timedelta(hours=12)
_display = Display()


def _run(cmd: list[str]) -> str:
    """Run a command and return stdout; raise with stderr on failure."""
    if shutil.which(cmd[0]) is None:
        raise RuntimeError(f"{cmd[0]} is not installed on the controller")
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"{cmd[0]} exited {proc.returncode}")
    return proc.stdout


def _fetch(url: str) -> str:
    """GET an HTTPS URL and return the body; raise on an HTTP error."""
    if not url.startswith("https://"):
        raise ValueError(f"refusing to fetch {url}")
    request = urllib.request.Request(url, headers={"User-Agent": "aged_release"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode()


def _now() -> datetime:
    return datetime.now(UTC)


def _parse_time(value: str) -> datetime:
    """Parse an RFC 3339 timestamp into UTC.

    skopeo reports nanoseconds, which fromisoformat rejects, so the fraction is
    cut to microseconds. A timestamp without an offset is taken as UTC.
    """
    text = value.strip().replace("Z", "+00:00")
    match = re.fullmatch(
        r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d+))?([+-]\d{2}:\d{2})?", text
    )
    if not match:
        raise ValueError(f"unrecognised timestamp {value!r}")
    base, fraction, offset = match.groups()
    iso = (
        base
        + (f".{fraction[:6].ljust(6, '0')}" if fraction else "")
        + (offset or "+00:00")
    )
    return datetime.fromisoformat(iso).astimezone(UTC)


def _iso(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def version_key(tag: str) -> list[int]:
    """Order tags by their numeric components, e.g. 2025.10.1 > 2025.6.9."""
    return [int(n) for n in re.findall(r"\d+", tag)]


def ordered(versions: list[str], pattern: str) -> list[str]:
    """Keep versions matching the pattern, newest first."""
    regex = re.compile(pattern)
    return sorted(
        (v for v in versions if regex.search(v)), key=version_key, reverse=True
    )


def select(
    candidates: list[dict],
    pattern: str,
    days: int,
    now: datetime,
    exempt: Mapping[str, str] = _NO_EXEMPT,
) -> dict:
    """Return the newest candidate matching the pattern and at least days old.

    A version in exempt counts as old enough whatever its age, but only while
    the candidate's content is the one exempt names for it.
    """
    by_version = {c["version"]: c for c in candidates}
    for version in ordered(list(by_version), pattern):
        content = by_version[version].get("content")
        if version in exempt and content is not None and content == exempt[version]:
            return by_version[version]
        if now - by_version[version]["published"] >= timedelta(days=days):
            return by_version[version]
    raise AnsibleLookupError(
        f"no version matching {pattern} is at least {days} day(s) old"
    )


def _json(run: Callable[[list[str]], str], cmd: list[str]):
    return json.loads(run(cmd))


def _pages(run: Callable[[list[str]], str], path: str) -> list:
    """Read every page of a GitHub list endpoint as one flat list."""
    return [
        item
        for page in _json(run, ["gh", "api", "--paginate", "--slurp", path])
        for item in page
    ]


# A reproducible build sets Created to the epoch or year 1, which would make
# every tag look old enough and silently skip the cooldown.
_EARLIEST_CREATED = datetime(2000, 1, 1, tzinfo=UTC)

_DOCKER_HUB = ("docker.io", "index.docker.io", "registry-1.docker.io")
_READ_PACKAGES_HINT = "gh auth refresh -s read:packages"


def _registry(repo: str) -> tuple[str, str]:
    """Split an image name into its registry and the path within it."""
    first, sep, rest = repo.partition("/")
    if sep and ("." in first or ":" in first or first == "localhost"):
        return first, rest
    return "docker.io", repo


def _docker_hub_pushed(path, fetch):
    """Return a function giving the Docker Hub push time of a tag at a digest."""
    namespace, _, name = path.rpartition("/")
    # Official images live in the library namespace.
    namespace = namespace or "library"

    def pushed(tag, digest):
        data = json.loads(
            fetch(
                f"https://hub.docker.com/v2/namespaces/{namespace}"
                f"/repositories/{name}/tags/{tag}"
            )
        )
        if not data.get("tag_last_pushed"):
            raise AnsibleLookupError(
                f"Docker Hub reports no push time for {namespace}/{name}:{tag}"
            )
        if data.get("digest") != digest:
            # The push time belongs to another digest, so it does not date the
            # one that would be pinned.
            _display.vvv(
                f"aged_release: {namespace}/{name}:{tag} is {data.get('digest')} "
                f"on Docker Hub but {digest} in the registry"
            )
            return None
        return _parse_time(data["tag_last_pushed"])

    return pushed


def _ghcr_pushed(path, run):
    """Return a function giving the GitHub creation time of a package digest."""
    owner, _, name = path.partition("/")
    kind = (
        "orgs"
        if _json(run, ["gh", "api", f"users/{owner}"]).get("type") == "Organization"
        else "users"
    )
    base = (
        f"{kind}/{owner}/packages/container/{urllib.parse.quote(name, safe='')}"
        "/versions?per_page=100"
    )
    created: dict[str, str | None] = {}
    page = 0
    exhausted = False

    def pushed(tag, digest):
        nonlocal page, exhausted
        # Versions are listed newest first, so recent tags need few pages.
        while digest not in created and not exhausted:
            page += 1
            try:
                versions = _json(run, ["gh", "api", f"{base}&page={page}"])
            except RuntimeError as exc:
                if "HTTP 403" in str(exc) or "HTTP 404" in str(exc):
                    raise AnsibleLookupError(
                        f"cannot read the package versions of ghcr.io/{path}; give "
                        "the controller's gh token the read:packages scope with "
                        f"`{_READ_PACKAGES_HINT}`"
                    ) from exc
                raise
            for item in versions:
                created[item["name"]] = item.get("created_at")
            exhausted = len(versions) < 100
        if not created.get(digest):
            raise AnsibleLookupError(
                f"GitHub lists no creation time for ghcr.io/{path}:{tag} at {digest}"
            )
        return _parse_time(str(created[digest]))

    return pushed


def _push_times(repo, run, fetch):
    registry, path = _registry(repo)
    if registry in _DOCKER_HUB:
        return _docker_hub_pushed(path, fetch)
    if registry == "ghcr.io":
        return _ghcr_pushed(path, run)
    raise AnsibleLookupError(
        f"{repo}: {registry} offers no push time to age images by; "
        "only Docker Hub and ghcr.io images can have a cooldown"
    )


def _oci(
    repo,
    pattern,
    days,
    platform,
    run,
    fetch,
    now,
    exempt: Mapping[str, str] = _NO_EXEMPT,
):
    os_name, _, arch = (platform or "linux/amd64").partition("/")
    tags = _json(run, ["skopeo", "list-tags", f"docker://{repo}"])["Tags"]
    pushed = None if days == 0 else _push_times(repo, run, fetch)
    for tag in ordered(tags, pattern):
        # Inspecting is one request per tag, so stop at the first aged tag.
        meta = _json(
            run,
            [
                "skopeo",
                "--override-os",
                os_name,
                "--override-arch",
                arch,
                "inspect",
                f"docker://{repo}:{tag}",
            ],
        )
        if exempt.get(tag) == meta["Digest"]:
            return {"version": tag, "ref": f"{repo}:{tag}@{meta['Digest']}"}
        if pushed is None:
            created = _parse_time(meta["Created"])
            if created < _EARLIEST_CREATED:
                raise AnsibleLookupError(
                    f"{repo}:{tag} Created {meta['Created']} is before 2000"
                )
        else:
            created = pushed(tag, meta["Digest"])
            if created is None:
                continue
        if now - created >= timedelta(days=days):
            return {"version": tag, "ref": f"{repo}:{tag}@{meta['Digest']}"}
    raise AnsibleLookupError(
        f"no tag of {repo} matching {pattern} is at least {days} day(s) old"
    )


def _find_asset(assets, asset, version):
    """Return the asset whose name matches, with {version} with or without v."""
    names = (
        asset.replace("{version}", version.lstrip("v")),
        asset.replace("{version}", version),
    )
    return next((item for item in assets if item["name"] in names), None)


def _release(
    repo, pattern, days, asset, run, now, exempt: Mapping[str, str] = _NO_EXEMPT
):
    releases = _pages(run, f"repos/{repo}/releases?per_page=100")
    candidates = []
    for r in releases:
        if r["draft"] or r["prerelease"] or not r.get("published_at"):
            continue
        published = _parse_time(r["published_at"])
        item = None if asset is None else _find_asset(r["assets"], asset, r["tag_name"])
        if item is not None:
            # An asset can be uploaded again after its release is published.
            if not item.get("updated_at"):
                raise AnsibleLookupError(
                    f"{repo} {r['tag_name']} {item['name']} has no upload time"
                )
            published = max(published, _parse_time(item["updated_at"]))
        candidates.append(
            {
                "version": r["tag_name"],
                "published": published,
                "asset": item,
                # Without an asset no content identifies the release.
                "content": None if item is None else item.get("digest"),
            }
        )
    try:
        chosen = select(candidates, pattern, days, now, exempt)
    except AnsibleLookupError as exc:
        raise AnsibleLookupError(f"{repo}: {exc}") from exc
    if asset is None:
        return {"version": chosen["version"], "url": "", "checksum": ""}
    item = chosen["asset"]
    if item is None:
        name = asset.replace("{version}", chosen["version"].lstrip("v"))
        raise AnsibleLookupError(
            f"{repo} {chosen['version']} has no asset named {name}"
        )
    checksum = item.get("digest") or ""
    if not checksum:
        _display.vvv(
            f"aged_release: {repo} {chosen['version']} {item['name']} has no digest"
        )
    return {
        "version": chosen["version"],
        "url": item["browser_download_url"],
        "checksum": checksum,
    }


def _on_branch(repo, sha, head, run):
    """Return whether sha is head or one of its ancestors."""
    try:
        status = _json(
            run,
            [
                "gh",
                "api",
                f"repos/{repo}/compare/{sha}...{head}?per_page=1",
                "--jq",
                "{status}",
            ],
        )["status"]
    except RuntimeError as exc:
        # GitHub answers 404 when the two commits share no history.
        if "HTTP 404" in str(exc):
            return False
        raise
    return status in ("ahead", "identical")


def _default_branch(repo, expected, run):
    """Return the repository's default branch, refusing one other than expected."""
    branch = _json(run, ["gh", "api", f"repos/{repo}"])["default_branch"]
    if expected is not None and branch != expected:
        raise AnsibleLookupError(
            f"{repo}: the default branch is {branch}, not {expected}; review the "
            "repository before following the new branch"
        )
    return branch


def _tag(
    repo,
    pattern,
    days,
    run,
    now,
    expected=None,
    prerelease=True,
    exempt: Mapping[str, str] = _NO_EXEMPT,
):
    tags = _pages(run, f"repos/{repo}/tags?per_page=100")
    shas = {t["name"]: t["commit"]["sha"] for t in tags}
    names = ordered(list(shas), pattern)
    if days == 0:
        for name in names:
            commit = _json(run, ["gh", "api", f"repos/{repo}/commits/{shas[name]}"])
            if _parse_time(commit["commit"]["committer"]["date"]) <= now:
                return {"version": name, "commit": shas[name]}
    else:
        chosen = _aged_tag(
            repo, names, shas, days, run, now, expected, prerelease, exempt
        )
        if chosen is not None:
            return {"version": chosen, "commit": shas[chosen]}
    raise AnsibleLookupError(
        f"no tag of {repo} matching {pattern} is at least {days} day(s) old"
    )


def _aged_tag(
    repo,
    names,
    shas,
    days,
    run,
    now,
    expected=None,
    prerelease=True,
    exempt: Mapping[str, str] = _NO_EXEMPT,
):
    """Return the newest tag whose release and commit are both days old.

    A tag in exempt at the commit exempt names skips both age checks, but the
    expected default branch and the prerelease policy still apply.
    """
    releases = _pages(run, f"repos/{repo}/releases?per_page=100")
    published = {
        r["tag_name"]: _parse_time(r["published_at"])
        for r in releases
        if not r["draft"]
        and r.get("published_at")
        and (prerelease or not r.get("prerelease"))
    }
    excluded = (
        set()
        if prerelease
        else {r["tag_name"] for r in releases if r.get("prerelease")}
    )
    branch = head = None
    for name in names:
        if exempt.get(name) == shas[name] and name not in excluded:
            # The exception waives the age only, so the commit must still be
            # on the default branch, checked against its current head.
            current = _default_branch(repo, expected, run)
            if _on_branch(repo, shas[name], current, run):
                return name
            _display.vvv(
                f"aged_release: {repo} exempt tag {name} is at {shas[name]}, "
                f"which is not on {current}"
            )
        if name not in published:
            # Without a release GitHub records no time to age the tag by, so
            # it is never taken; an older tag with a release may still be.
            _display.vvv(f"aged_release: {repo} tag {name} has no published release")
            continue
        if now - published[name] < timedelta(days=days):
            continue
        if head is None:
            branch = _default_branch(repo, expected, run)
            head = _pushed_head(repo, branch, days, run, now)
        # The release dates the tag name only; a tag can be moved, or an old
        # release renamed, onto a commit pushed a minute ago.
        if _on_branch(repo, shas[name], head, run):
            return name
        _display.vvv(
            f"aged_release: {repo} tag {name} is at {shas[name]}, which {branch} "
            f"did not hold {days} day(s) ago"
        )
    return None


_NULL_SHA = "0" * 40


def _pushed_head(repo, branch, days, run, now):
    """Return the branch head left by the newest push at least days old."""
    ref = f"refs/heads/{branch}"
    cutoff = now - timedelta(days=days)
    # Merges through the web interface are recorded as pr_merge or
    # merge_queue_merge rather than push, so every activity that leaves the
    # branch at a commit counts.
    activities = sorted(
        (
            a
            for a in _pages(run, f"repos/{repo}/activity?ref={ref}&per_page=100")
            if a.get("ref") == ref
            and a["activity_type"] != "branch_deletion"
            and a.get("after")
            and a["after"] != _NULL_SHA
        ),
        key=lambda a: _parse_time(a["timestamp"]),
        reverse=True,
    )
    for activity in activities:
        if _parse_time(activity["timestamp"]) <= cutoff:
            return activity["after"]
    raise AnsibleLookupError(
        f"{repo} has no push to {branch} at least {days} day(s) old"
    )


def _commit(repo, days, run, now, message=None, expected=None):
    branch = _default_branch(repo, expected, run)
    if days == 0:
        query = f"sha={branch}&until={_iso(now)}"
    else:
        head = _pushed_head(repo, branch, days, run, now)
        if message is None:
            return {"commit": head}
        query = f"sha={head}"
    if message is None:
        commits = _json(run, ["gh", "api", f"repos/{repo}/commits?{query}&per_page=1"])
        if not commits:
            raise AnsibleLookupError(
                f"{repo} has no commit on {branch} at least {days} day(s) old"
            )
        return {"commit": commits[0]["sha"]}
    # One page: a project that marks releases with a commit subject releases far
    # more often than once per 100 commits.
    commits = _json(run, ["gh", "api", f"repos/{repo}/commits?{query}&per_page=100"])
    regex = re.compile(message)
    for commit in commits:
        match = regex.search(commit["commit"]["message"].split("\n", 1)[0])
        if match:
            return {"version": match.group(1), "commit": commit["sha"]}
    raise AnsibleLookupError(
        f"no commit of {repo} on {branch} matching {message} is at least {days} day(s) old"
    )


def resolve(
    term: str,
    *,
    pattern: str,
    days: int,
    platform: str | None,
    asset: str | None,
    run: Callable[[list[str]], str],
    fetch: Callable[[str], str],
    now: datetime,
    message: str | None = None,
    branch: str | None = None,
    prerelease: bool = True,
    exempt: Mapping[str, str] = _NO_EXEMPT,
) -> dict:
    kind, sep, source = term.partition(":")
    if not sep or not source:
        raise AnsibleLookupError(f"aged_release: malformed term {term!r}")
    if branch is not None and kind in ("oci", "github-release"):
        raise AnsibleLookupError(
            f"aged_release: {term}: branch applies only to github-tag: and github-commit:"
        )
    if not prerelease and kind != "github-tag":
        raise AnsibleLookupError(
            f"aged_release: {term}: prerelease applies only to github-tag:"
        )
    try:
        if kind == "oci":
            return _oci(source, pattern, days, platform, run, fetch, now, exempt)
        if kind == "github-release":
            return _release(source, pattern, days, asset, run, now, exempt)
        if kind == "github-tag":
            return _tag(source, pattern, days, run, now, branch, prerelease, exempt)
        if kind == "github-commit":
            return _commit(source, days, run, now, message, branch)
    except AnsibleLookupError:
        raise
    except Exception as exc:
        raise AnsibleLookupError(f"aged_release: {term}: {exc}") from exc
    raise AnsibleLookupError(f"aged_release: unknown source type {kind!r}")


def _state_dir() -> Path:
    """Return the directory that keeps the lookup's files on the controller."""
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "aged_release"


def _cache_path() -> Path:
    """One file per ansible-playbook run.

    Ansible templates each task in a worker forked per host, so a module-level
    cache dies with the worker. The workers share the playbook's process group,
    which keys a file every host and task of the run can read. The file lives
    in the state directory, which only the controller user can open.
    """
    return _state_dir() / f"run-{os.getpgrp()}.json"


def _remove_expired_run_caches(directory: Path) -> None:
    """Delete run caches whose entries have all outlived the cache TTL."""
    cutoff = time.time() - _CACHE_TTL.total_seconds()
    for path in directory.glob("run-*.json"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
        except FileNotFoundError:
            # Another run removed it first.
            pass


def _cached(key: tuple, compute: Callable[[], dict]) -> dict:
    if key in _CACHE:
        return _CACHE[key]
    path = _cache_path()
    if not path.exists():
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        _remove_expired_run_caches(path.parent)
    name = json.dumps(key)
    with open(path, "a+", encoding="utf-8") as handle:
        # Held across the resolution so parallel hosts resolve a term once.
        fcntl.flock(handle, fcntl.LOCK_EX)
        handle.seek(0)
        try:
            data = json.loads(handle.read() or "{}")
        except json.JSONDecodeError:
            data = {}
        entry = data.get(name)
        if entry and _now() - datetime.fromisoformat(entry["at"]) < _CACHE_TTL:
            result = entry["value"]
        else:
            result = compute()
            data[name] = {"at": _now().isoformat(), "value": result}
            handle.seek(0)
            handle.truncate()
            handle.write(json.dumps(data))
    _CACHE[key] = result
    return result


_EXCEPTION_KEYS = frozenset({"content", "evidence", "source", "until", "version"})
_EXCEPTIONS_ERROR = "aged_release: supply_chain_cooldown_exceptions: "
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# The content an exception pins, by source type: an image or release asset
# digest, or a tag's commit SHA. Other source types cannot have exceptions.
_EXCEPTION_CONTENT = {
    "github-release": re.compile(r"^sha256:[0-9a-f]{64}$"),
    "github-tag": re.compile(r"^[0-9a-f]{40}$"),
    "oci": re.compile(r"^sha256:[0-9a-f]{64}$"),
}


def _check_exception(entry: object) -> dict[str, str]:
    """Return entry if it is a well-formed exception; raise otherwise."""
    if (
        not isinstance(entry, dict)
        or set(entry) != _EXCEPTION_KEYS
        or not all(isinstance(value, str) for value in entry.values())
    ):
        raise AnsibleLookupError(
            f"{_EXCEPTIONS_ERROR}{entry!r} needs exactly the string keys "
            "content, evidence, source, until, and version"
        )
    kind = entry["source"].partition(":")[0]
    if kind not in _EXCEPTION_CONTENT:
        raise AnsibleLookupError(
            f"{_EXCEPTIONS_ERROR}source {entry['source']!r} cannot have an "
            "exception; only oci:, github-release:, and github-tag: sources can"
        )
    if not _EXCEPTION_CONTENT[kind].match(entry["content"]):
        raise AnsibleLookupError(
            f"{_EXCEPTIONS_ERROR}content {entry['content']!r} is not a "
            f"{'commit SHA' if kind == 'github-tag' else 'sha256 digest'}"
        )
    if not entry["evidence"].startswith("https://"):
        raise AnsibleLookupError(
            f"{_EXCEPTIONS_ERROR}evidence {entry['evidence']!r} is not an https URL"
        )
    try:
        if not _DATE.match(entry["until"]):
            raise ValueError(entry["until"])
        date.fromisoformat(entry["until"])
    except ValueError:
        raise AnsibleLookupError(
            f"{_EXCEPTIONS_ERROR}until {entry['until']!r} is not a YYYY-MM-DD date"
        ) from None
    return entry


def parse_exceptions(
    entries: object, term: str, now: datetime
) -> tuple[dict[str, str], ...]:
    """Validate every cooldown exception and return those in force for term.

    Every entry is checked, not only the matching ones, so a typo in any entry
    fails the run instead of silently leaving the cooldown in place. An entry
    stops applying at the start of its until date in UTC.
    """
    if entries is None:
        return ()
    if not isinstance(entries, list):
        raise AnsibleLookupError(f"{_EXCEPTIONS_ERROR}expected a list")
    checked = [_check_exception(entry) for entry in entries]
    today = now.astimezone(UTC).date()
    return tuple(
        entry
        for entry in checked
        if entry["source"] == term and today < date.fromisoformat(entry["until"])
    )


def _content(result: dict) -> str:
    """Return the digest or commit SHA a resolved result pins."""
    if "ref" in result:
        return result["ref"].rpartition("@")[2]
    return result.get("commit") or result.get("checksum") or ""


class LookupModule(LookupBase):
    def run(self, terms, variables=None, **kwargs):  # pyright: ignore[reportIncompatibleMethodOverride]  ansible-core leaves LookupBase.run unannotated, so its return type is inferred as None
        variables = variables or {}
        pattern = kwargs.get("pattern", DEFAULT_PATTERN)
        days = kwargs.get("days")
        if days is None:
            days = variables.get("supply_chain_cooldown_days")
        if days is None:
            raise AnsibleLookupError(
                "aged_release: days is not set and supply_chain_cooldown_days is undefined"
            )
        days = int(days)
        platform = kwargs.get("platform")
        asset = kwargs.get("asset")
        message = kwargs.get("message")
        branch = kwargs.get("branch")
        prerelease = bool(kwargs.get("prerelease", True))
        results = []
        for term in terms:
            exceptions = parse_exceptions(
                variables.get("supply_chain_cooldown_exceptions"), term, _now()
            )
            exempt = {entry["version"]: entry["content"] for entry in exceptions}
            key = (
                term,
                pattern,
                days,
                platform,
                asset,
                message,
                branch,
                prerelease,
                tuple(sorted(exempt.items())),
            )
            result = _cached(
                key,
                lambda term=term, exempt=exempt: resolve(
                    term,
                    pattern=pattern,
                    days=days,
                    platform=platform,
                    asset=asset,
                    run=_run,
                    fetch=_fetch,
                    now=_now(),
                    message=message,
                    branch=branch,
                    prerelease=prerelease,
                    exempt=exempt,
                ),
            )
            version = result.get("version")
            if days > 0 and version in exempt and _content(result) == exempt[version]:
                entry = next(e for e in exceptions if e["version"] == version)
                _display.warning(
                    f"aged_release: {term} resolved {version} at {entry['content']} "
                    "under supply_chain_cooldown_exceptions without checking its "
                    f"age against the {days}-day cooldown; evidence "
                    f"{entry['evidence']}, until {entry['until']}"
                )
            results.append(result)
        return results
