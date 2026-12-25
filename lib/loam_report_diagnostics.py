"""Bounded runtime evidence. Only selected machine fields can enter a report."""

import json
import os
import platform
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import loam_config as lc
import loam_failures
import loam_lane_notice
import loam_waiters

def instant(value):
    at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if at.tzinfo is None:
        raise ValueError("--at needs an ISO timestamp with its time zone")
    return at.astimezone(timezone.utc)


LIMIT = 4096
STAGES = {"preflight", "identity", "invoke", "account_refused", "lock_timeout",
          "crash", "died_mid_run", "cancelled", "landing", "session", "timeout"}
IDENTITY_VERDICTS = {"NO NO", "NO YES", "YES YES"}
FAILURE_KINDS = set(loam_failures.KINDS)


def bounded(text, size):
    data = text.encode()
    return text if len(data) <= size else data[:size - 4].decode(errors="ignore") + " …"


def metadata(path):
    try:
        with path.open("rb") as f:
            data = json.loads(f.read(65536))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def context():
    import loam_broker
    import loam_lock

    lane_raw = os.getenv("LOAM_WAKE", "")
    lane = loam_waiters.lane_kind(lane_raw)
    agent = os.getenv("LOAM_AGENT") or Path(os.getenv("CLAUDE_PROJECT_DIR") or os.getcwd()).name
    session = os.getenv("LOAM_SESSION_ID", "")
    job = lane_raw.partition(":")[2]
    info = {}
    if lane == "job" and loam_waiters.JOB_ID_RE.fullmatch(job):
        info = metadata(lc.JOBS / job / "engine.json")
    elif lane == "conversation" and re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", session):
        info = metadata(loam_broker.SESSION_DIR / f"{session}.json")
        agent = info.get("agent") or agent
    elif re.fullmatch(r"[a-z0-9_-]+", agent):
        info = loam_lock._read_holder(loam_lock.LOCK_DIR / f"agent-{agent}.lock") or {}
    return ("engineer" if lane == "job" else lane, agent, info, job)


def status():
    try:
        proc = subprocess.run([str(lc.ROOT / "bin/loam-status"), "--json"],
                              capture_output=True, timeout=18)
        data = json.loads(proc.stdout)
        return ", ".join(f"{row['key']} {row['state']}" for row in data["parts"]
                         if re.fullmatch(r"[a-z-]{1,32}", row["key"])
                         and row["state"] in {"ok", "problem", "waiting"}) or "unavailable"
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        return "unavailable"


def plugins():
    import loam_plugins
    try:
        rows = loam_plugins._rows()
        return ", ".join(f"{r['id']} {r.get('version') or 'unknown'}"
                         for r in rows if r["effective"]) or "none"
    except (ValueError, OSError, KeyError):
        return "unavailable"


def errors(lane, agent, job, now):
    # Do not copy free-form errors, stderr, prompts, note names or log messages.
    # A runtime failure row can contain the complete input alongside its exit code.
    lines = []
    path = None
    if lane == "engineer":
        path = lc.LOGS / "engineer.jsonl"
    elif lane in {"wake", "cron"} and re.fullmatch(r"[a-z0-9_-]+", agent):
        path = lc.LOGS / f"wake-{agent}.jsonl"
    for row in loam_lane_notice._tail_rows(path) if path else ():
        ts = row.get("finished") or row.get("ts")
        try:
            at = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
            age = (now - at).total_seconds()
        except (ValueError, TypeError):
            continue
        if not 0 <= age <= 3600 or row.get("ok") is not False:
            continue
        if lane == "engineer" and row.get("job_id") != job:
            continue
        if lane != "engineer" and row.get("lane", "reflection") != os.getenv("LOAM_WAKE"):
            continue
        stage = row.get("stage") or row.get("landing")
        stage = stage if isinstance(stage, str) and stage in STAGES else "run failed"
        code = row.get("returncode")
        detail = []
        if type(code) is int:
            detail.append(f"exit {code}")
        if stage == "identity":
            fail = row.get("failure")
            fail_kind = fail.get("kind") if isinstance(fail, dict) else None
            if isinstance(fail_kind, str) and fail_kind in FAILURE_KINDS:
                detail.append(fail_kind)
            verdict = row.get("identity_verdict")
            if isinstance(verdict, str) and verdict in IDENTITY_VERDICTS:
                detail.append(f"verdict {verdict}")
            elif row.get("identity_probe_asked") is False:
                detail.append("no probe")
            if row.get("task_ran") is False:
                detail.append("task not run")
        elif stage == "account_refused" and row.get("refused_at") == "identity":
            detail.append("identity")
            fail = row.get("failure")
            fail_kind = fail.get("kind") if isinstance(fail, dict) else None
            if isinstance(fail_kind, str) and fail_kind in FAILURE_KINDS:
                detail.append(fail_kind)
            if row.get("identity_probe_asked") is False:
                detail.append("no probe")
            if row.get("task_ran") is False:
                detail.append("task not run")
        suffix = f" ({', '.join(detail)})" if detail else ""
        lines.append(f"{at.astimezone(timezone.utc):%H:%M UTC} {stage}{suffix}")
    # Broker failures also affect a running conversation or unfinished job.
    # Select machine-generated HTTP error codes and exception classes only.
    try:
        proc = subprocess.run(["journalctl", "--user", "-u", "loam-session-broker.service",
                               "-u", "loam-session-host.service", "--since",
                               f"@{int((now - timedelta(hours=1)).timestamp())}",
                               "--until", f"@{int(now.timestamp())}", "-n", "80",
                               "-o", "cat", "--no-pager"],
                              capture_output=True, timeout=3)
        if proc.returncode:
            lines.append("broker journal unavailable")
        for line in proc.stdout.decode(errors="replace").splitlines():
            match = re.search(r'HTTP/1\.[01]" ([45]\d\d)\b', line)
            if match:
                lines.append(f"broker HTTP {match[1]}")
            elif (match := re.match(r"^(TimeoutError|ConnectionError|PermissionError|"
                                    r"FileNotFoundError|BrokenPipeError):", line)):
                lines.append(f"broker {match[1]}")
    except (OSError, subprocess.TimeoutExpired):
        lines.append("broker journal unavailable")
    return "\n".join(lines[-5:]) or "no matching failures in the last hour"


def collect(at=None):
    import loam_update

    lane, agent, info, job = context()
    try:
        cur = loam_update.current()
        changes = "yes" if cur["local_commits"] or loam_update.dirt(cur["kind"]) else "no"
    except (OSError, ValueError, RuntimeError, loam_update.Refusal, subprocess.SubprocessError):
        cur, changes = {}, "unknown"
    try:
        system = platform.freedesktop_os_release().get("PRETTY_NAME") or platform.system()
    except OSError:
        system = platform.system()
    return bounded("\n".join([
        "### Diagnostics",
        f"Loam {cur.get('version') or 'unknown'}, commit {cur.get('commit') or 'unknown'}",
        f"Local changes since release: {changes}",
        f"OS: {system}",
        f"Provider/model: {info.get('provider') or info.get('engine') or 'unknown'} / "
        f"{info.get('model') or 'unknown'}",
        f"Lane: {lane}",
        "Status: " + bounded(status(), 512),
        "Plugins: " + bounded(plugins(), 1750),
        "Recent errors (UTC): " + errors(lane, agent, job, at or datetime.now(timezone.utc)),
    ]), LIMIT)


_URL_RE = re.compile(r"https?://[^\s<>'\"`)\]]+")
_PATH_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_./-])"
    r"(?:(?:<loam>|<plugins>|~)/|/)?"
    r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+"
    r"(?::\d+(?:-\d+)?|#L\d+(?:-L?\d+)?)?"
)
_LINE_SUFFIX_RE = re.compile(r"(?::\d+(?:-\d+)?|#L\d+(?:-L?\d+)?)$")
_CHANGED_SAMPLE_MAX = 8


def _git_out(root: Path, *args: str) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True, text=True, timeout=15, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _checkout_root(root: Path | str | None = None) -> Path:
    if root is not None:
        return Path(root)
    tree = os.getenv("LOAM_JOB_TREE")
    if tree and os.getenv("LOAM_JOB_CANONICAL") == str(lc.ROOT):
        return Path(tree)
    return lc.ROOT


def _release_tag(root: Path) -> tuple[str | None, str | None]:
    version = None
    try:
        data = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        if isinstance(data.get("version"), str) and data["version"].strip():
            version = data["version"].strip()
    except (OSError, ValueError):
        pass
    if not version:
        return None, None
    for cand in (version, f"v{version}"):
        res = _git_out(root, "rev-parse", "-q", "--verify", f"refs/tags/{cand}^{{commit}}")
        if res and res.returncode == 0:
            return version, cand
    return version, None


def _parse_name_status(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[1].strip():
            out[parts[1].strip()] = parts[0][:1]
    return out


def _describe_plugin(row: dict) -> tuple[str, str | None]:
    src = row.get("source") if isinstance(row.get("source"), dict) else {}
    kind = src.get("kind")
    if kind == "link" and src.get("repo"):
        repo = f"https://github.com/{src['repo']}"
        if row.get("edited") or row.get("personal"):
            return f"from {repo}, locally edited on this install", repo
        return f"from {repo}", repo
    if kind == "link" and src.get("url"):
        url = str(src["url"])
        if row.get("edited") or row.get("personal"):
            return f"from {url}, locally edited on this install", url
        return f"from {url}", url
    upstream = row.get("upstream") if isinstance(row.get("upstream"), dict) else {}
    if upstream.get("repo"):
        repo = f"https://github.com/{upstream['repo']}"
        return f"built locally on this install (forked from {repo})", repo
    return "built locally on this install", None


def _load_plugin_maps() -> tuple[dict[str, dict], dict[str, dict], Path]:
    import loam_plugins
    try:
        yours_root = loam_plugins.yours_root()
    except Exception:  # noqa: BLE001
        yours_root = lc.PLUGINS
    try:
        rows = loam_plugins._rows()
    except Exception:  # noqa: BLE001
        rows = []
    yours = {r["id"]: r for r in rows if r.get("layer") == "yours" and r.get("id")}
    shipped = {r["id"]: r for r in rows if r.get("layer") == "shipped" and r.get("id")}
    return yours, shipped, yours_root


def _extract_path_candidates(texts: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in texts:
        cleaned = _URL_RE.sub(" ", raw or "")
        for m in _PATH_TOKEN_RE.finditer(cleaned):
            tok = m.group(0).rstrip(".,:;)]}'\"")
            tok = _LINE_SUFFIX_RE.sub("", tok)
            if not tok or "/" not in tok or tok in seen:
                continue
            seen.add(tok)
            out.append(tok)
    return out


def code_origin(
    *texts: str,
    files: list[str] | None = None,
    root: Path | str | None = None,
) -> dict:
    """Inspect whether files or plugins named in a draft (or diff) belong to the
    running Loam release, local install changes, or a Yours plugin.

    Local-only context shown to the agent before sending; never included in the
    public report body.
    """
    checkout = _checkout_root(root)
    version, tag = _release_tag(checkout)
    yours, shipped, yours_root = _load_plugin_maps()

    committed: dict[str, str] = {}
    working: dict[str, str] = {}
    untracked: set[str] = set()
    local_commit_count = 0

    if tag:
        c_res = _git_out(checkout, "rev-list", "--no-merges", "--count", f"refs/tags/{tag}..HEAD")
        if c_res and c_res.returncode == 0 and c_res.stdout.strip().isdigit():
            local_commit_count = int(c_res.stdout.strip())
        d_res = _git_out(checkout, "diff", "--no-renames", "--name-status", f"refs/tags/{tag}", "HEAD")
        if d_res and d_res.returncode == 0:
            committed = _parse_name_status(d_res.stdout)
    else:
        c_res = _git_out(checkout, "rev-list", "--no-merges", "--count", "HEAD", "--not", "--tags")
        if c_res and c_res.returncode == 0 and c_res.stdout.strip().isdigit():
            local_commit_count = int(c_res.stdout.strip())

    w_res = _git_out(checkout, "diff", "--no-renames", "--name-status", "HEAD")
    if w_res and w_res.returncode == 0:
        working = _parse_name_status(w_res.stdout)
    u_res = _git_out(checkout, "ls-files", "--others", "--exclude-standard")
    if u_res and u_res.returncode == 0:
        untracked = {ln.strip() for ln in u_res.stdout.splitlines() if ln.strip()}

    all_changed = sorted(set(committed) | set(working) | untracked)

    def _in_tag(rel: str) -> bool:
        if not tag:
            return False
        res = _git_out(checkout, "cat-file", "-e", f"refs/tags/{tag}:{rel}")
        return bool(res and res.returncode == 0)

    def _commits_on(rel: str) -> int:
        if not tag:
            return 0
        res = _git_out(checkout, "rev-list", "--no-merges", "--count", f"refs/tags/{tag}..HEAD", "--", rel)
        if res and res.returncode == 0 and res.stdout.strip().isdigit():
            return int(res.stdout.strip())
        return 0

    def _classify_checkout_path(rel: str) -> dict | None:
        rel = rel.lstrip("./").rstrip("/")
        if not rel or ".." in Path(rel).parts or rel.startswith("/"):
            return None
        disk = checkout / rel
        prefix_slash = rel + "/"
        under_committed = {p: st for p, st in committed.items() if p.startswith(prefix_slash)}
        under_working = {p: st for p, st in working.items() if p.startswith(prefix_slash)}
        under_untracked = {p for p in untracked if p.startswith(prefix_slash)}
        exists_in_tag = _in_tag(rel)
        exists_on_disk = disk.exists()
        known = (
            rel in committed or rel in working or rel in untracked
            or exists_on_disk or exists_in_tag
            or bool(under_committed or under_working or under_untracked)
        )
        if not known:
            return None

        entry: dict = {"path": rel, "layer": "loam"}
        # Note if a shipped plugin path is shadowed by a Yours plugin of the same id.
        parts = Path(rel).parts
        if len(parts) >= 2 and parts[0] == "plugins" and parts[1] in yours:
            origin_desc, repo_url = _describe_plugin(yours[parts[1]])
            entry["overridden_by_plugin"] = parts[1]
            entry["plugin_origin"] = origin_desc
            if repo_url:
                entry["plugin_repo"] = repo_url

        if not tag:
            entry["status"] = "unknown"
            return entry

        if exists_on_disk and disk.is_dir():
            sub_changed = sorted(set(under_committed) | set(under_working) | under_untracked)
            if not exists_in_tag:
                entry["status"] = "local_only"
            elif sub_changed:
                entry["status"] = "locally_changed"
                entry["changed_count"] = len(sub_changed)
            else:
                entry["status"] = "matches_release"
            return entry

        c_st = committed.get(rel)
        w_st = working.get(rel)
        if rel in untracked or c_st == "A":
            if exists_in_tag:
                entry["status"] = "locally_changed"
            else:
                entry["status"] = "local_only"
                if rel in untracked:
                    entry["uncommitted"] = True
                else:
                    entry["local_commits"] = _commits_on(rel)
        elif w_st == "D" or c_st == "D":
            entry["status"] = "deleted_locally"
            if w_st == "D":
                entry["uncommitted"] = True
        elif c_st or w_st:
            entry["status"] = "locally_changed"
            if c_st:
                entry["local_commits"] = _commits_on(rel)
            if w_st:
                entry["uncommitted"] = True
        elif exists_in_tag:
            entry["status"] = "matches_release"
        else:
            entry["status"] = "local_only"
            entry["uncommitted"] = True
        return entry

    yours_prefixes = [
        str(yours_root).rstrip("/") + "/",
        str(lc.PLUGINS).rstrip("/") + "/",
        "<plugins>/",
    ]
    if yours_root == lc.HOME / "plugins" or lc.PLUGINS == lc.HOME / "plugins":
        yours_prefixes.append("~/plugins/")
    loam_prefixes = [
        str(checkout).rstrip("/") + "/",
        str(lc.ROOT).rstrip("/") + "/",
        "<loam>/",
    ]

    items: list[dict] = []
    seen_paths: set[str] = set()
    seen_yours_plugins: set[str] = set()

    def _add_yours_plugin(pid: str, display_path: str | None) -> None:
        key = display_path or f"plugin:{pid}"
        if key in seen_paths:
            return
        seen_paths.add(key)
        seen_yours_plugins.add(pid)
        row = yours.get(pid)
        if row is not None:
            origin_desc, repo_url = _describe_plugin(row)
        else:
            origin_desc, repo_url = "installed in plugins folder (not part of Loam)", None
        entry: dict = {
            "status": "yours_plugin",
            "layer": "yours",
            "plugin": pid,
            "origin": origin_desc,
        }
        if display_path:
            entry["path"] = display_path
        if repo_url:
            entry["repo"] = repo_url
        items.append(entry)

    def _inspect_token(tok: str) -> None:
        for pref in yours_prefixes:
            if tok.startswith(pref):
                rest = tok[len(pref):].lstrip("/")
                pid = rest.split("/", 1)[0]
                if pid and not pid.startswith("_"):
                    _add_yours_plugin(pid, f"<plugins>/{rest}")
                return
        for pref in loam_prefixes:
            if tok.startswith(pref):
                rel = tok[len(pref):].lstrip("/")
                if rel and rel not in seen_paths:
                    info = _classify_checkout_path(rel)
                    if info is not None:
                        seen_paths.add(rel)
                        items.append(info)
                return
        # Relative `plugins/<pid>/...` belonging to a Yours plugin (not in shipped checkout).
        if tok.startswith("plugins/"):
            rest = tok[len("plugins/"):]
            pid = rest.split("/", 1)[0]
            if pid in yours and pid not in shipped and not (checkout / tok).exists():
                _add_yours_plugin(pid, f"<plugins>/{rest}")
                return
        if not tok.startswith(("/", "~/", "<")):
            rel = tok.lstrip("./").rstrip("/")
            if rel and rel not in seen_paths:
                info = _classify_checkout_path(rel)
                if info is not None:
                    seen_paths.add(rel)
                    items.append(info)

    for rel in files or ():
        if rel and rel not in seen_paths:
            info = _classify_checkout_path(str(rel))
            if info is not None:
                seen_paths.add(info["path"])
                items.append(info)

    text_list = [t for t in texts if t]
    for tok in _extract_path_candidates(text_list):
        _inspect_token(tok)

    # Also surface Yours plugins mentioned by id or display name even without a file path.
    combined = _URL_RE.sub(" ", "\n".join(text_list))
    if combined.strip():
        for pid in sorted(yours):
            if pid in seen_yours_plugins:
                continue
            row = yours[pid]
            terms = [pid] if len(pid) >= 3 else []
            pname = str(row.get("name") or "").strip()
            if len(pname) >= 4 and pname.lower() != pid.lower():
                terms.append(pname)
            if any(re.search(rf"(?<![A-Za-z0-9_-]){re.escape(term)}(?![A-Za-z0-9_-])", combined, re.I)
                   for term in terms):
                _add_yours_plugin(pid, None)

    return {
        "version": version,
        "tag": tag,
        "local_commits": local_commit_count,
        "uncommitted_files": len(set(working) | untracked),
        "changed_files_total": len(all_changed),
        "changed_files_sample": all_changed[:_CHANGED_SAMPLE_MAX],
        "items": items,
    }


def format_code_origin(info: dict | None) -> str:
    """Plain-English code provenance block shown to the agent (never sent)."""
    if not isinstance(info, dict):
        return ""
    ver = info.get("version") or "unknown"
    tag = info.get("tag")
    commits = int(info.get("local_commits") or 0)
    uncommitted = int(info.get("uncommitted_files") or 0)
    changed_total = int(info.get("changed_files_total") or 0)
    sample = list(info.get("changed_files_sample") or [])
    items = list(info.get("items") or [])

    if commits or uncommitted or changed_total:
        bits = []
        if commits:
            bits.append(f"{commits} local {'commit' if commits == 1 else 'commits'}")
        if uncommitted:
            bits.append(f"{uncommitted} uncommitted {'file' if uncommitted == 1 else 'files'}")
        if changed_total:
            bits.append(f"{changed_total} {'file differs' if changed_total == 1 else 'files differ'} from release")
        summary = f"Checkout: Loam {ver} ({', '.join(bits)})"
    elif tag:
        summary = f"Checkout: stock Loam {ver} (matches release {tag}, no local changes)"
    else:
        summary = f"Checkout: Loam {ver} (no local release tag to compare against)"

    lines = ["Code origin (for you, not sent in the report):", summary]
    for it in items:
        st = it.get("status")
        if st == "yours_plugin":
            if it.get("path"):
                lines.append(f'  - {it["path"]} — Yours plugin "{it.get("plugin")}" ({it.get("origin")})')
            else:
                lines.append(f'  - plugin "{it.get("plugin")}" — Yours plugin ({it.get("origin")})')
            continue
        rel = it.get("path") or ""
        if st == "local_only":
            detail = f"local-only (not in Loam {ver})"
            if it.get("uncommitted"):
                detail = f"local-only, uncommitted (not in Loam {ver})"
        elif st == "locally_changed":
            extra = []
            if it.get("local_commits"):
                n = int(it["local_commits"])
                extra.append(f"{n} local {'commit' if n == 1 else 'commits'}")
            if it.get("uncommitted"):
                extra.append("uncommitted edits")
            if it.get("changed_count"):
                n = int(it["changed_count"])
                extra.append(f"{n} changed {'file' if n == 1 else 'files'}")
            detail = f"locally changed since Loam {ver}" + (f" ({', '.join(extra)})" if extra else "")
        elif st == "deleted_locally":
            detail = f"deleted locally since Loam {ver}"
        elif st == "matches_release":
            detail = f"matches Loam {ver}"
        else:
            detail = "in Loam checkout (no release tag to compare)"
        if it.get("overridden_by_plugin"):
            detail += f'; overridden by Yours plugin "{it["overridden_by_plugin"]}" ({it.get("plugin_origin")})'
        lines.append(f"  - {rel} — {detail}")

    if not items and changed_total:
        listed = ", ".join(sample)
        more = f", and {changed_total - len(sample)} more" if changed_total > len(sample) else ""
        lines.append(f"  No file paths or local plugins were named in this draft. Locally changed files: {listed}{more}.")
    return "\n".join(lines)
