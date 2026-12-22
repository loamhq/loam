#!/usr/bin/env python3
"""One dated record of a year, for the skill `their-year`.

It reads what is already in the owner's vault and writes nothing there:

  threads   <vault>/<conversations>/*.md        every message, owner and agents
            (`Conversations` by default, or `vault.conversations` from /etc/loam/loam.toml)
  archives  <vault>/Imports/<Service>/<year>/   pages unpacked from another assistant

and turns them into one list, oldest first, in the owner's own time zone, with
a message that appears twice kept once.

  python3 -I record.py build --tz America/Chicago [--year 2026] [--vault PATH] [--out DIR]
      writes DIR/record.jsonl and DIR/counts.json, and prints the counts.
  python3 -I record.py find 'REGEX' [--who owner|agents|all] [--out DIR] [--max N]
      prints matching lines from record.jsonl with their day, time and place.

Each line of record.jsonl is one message:
  at      local time, ISO 8601           day   YYYY-MM-DD in the owner's zone
  who     the speaker's name             owner true when the owner said it
  source  thread | import:<Service>
  where   the thread or conversation title              file  path under the vault
  id      the message's id in a thread, else null       text  the words

Their notes are not in it: a note has no speaker and often no date, so read
those yourself. A count is where to look, never the thing to say. Standard
library only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tomllib
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

DEFAULT_THREADS = "Conversations"
LEGACY_THREADS = "15_CONVERSATIONS"
IMPORTS = "Imports"
INSTALL_CONFIG = Path("/etc/loam/loam.toml")

HEADER = re.compile(r"^### ([^\n]+)\n<!-- loam (\{[^\n]*\}) -->[ \t]*(?:\n|\Z)", re.M)
OLD_TURN = re.compile(r"<!-- turn speaker=(\S+) timestamp=(\S+?) -->\n(?:### .*\n)?")
IMPORT_LINE = re.compile(r"^\*\*(.+?)\*\*(?: · (\d{4}-\d\d-\d\d \d\d:\d\d))?[ \t]*$")
FENCE_OPEN = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})(.*)$")
QUOTE_PREFIX = "> ↩ "
WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*")


def load_config() -> tuple[dict, bool]:
    """Read LOAM_CONFIG or /etc/loam/loam.toml if present.
    Returns (parsed_toml, explicit_env)."""
    env = os.environ.get("LOAM_CONFIG")
    path = Path(env) if env else INSTALL_CONFIG
    try:
        return tomllib.loads(path.read_text(encoding="utf-8")), bool(env)
    except (OSError, tomllib.TOMLDecodeError):
        return {}, bool(env)


def config_applies(vault: Path, cfg: dict, explicit_env: bool) -> bool:
    """True when `cfg` describes `vault` (explicit LOAM_CONFIG or matching paths.vault)."""
    if not cfg:
        return False
    if explicit_env:
        return True
    paths = cfg.get("paths")
    if isinstance(paths, dict) and paths.get("vault"):
        try:
            return Path(str(paths["vault"])).expanduser().resolve() == vault.resolve()
        except OSError:
            return False
    return False


def config_conversations(cfg: dict) -> str | None:
    vault_cfg = cfg.get("vault")
    if isinstance(vault_cfg, dict) and isinstance(vault_cfg.get("conversations"), str):
        name = vault_cfg["conversations"].strip().strip("/")
        if name:
            return name
    return None


def config_owner_ids(cfg: dict) -> tuple[str, set[str]]:
    owner_cfg = cfg.get("owner") if isinstance(cfg.get("owner"), dict) else {}
    primary = str(owner_cfg.get("id") or "owner").strip().lower() or "owner"
    ids = {primary}
    legacy = owner_cfg.get("legacy_ids")
    if isinstance(legacy, (list, tuple)):
        for item in legacy:
            s = str(item).strip().lower()
            if s:
                ids.add(s)
    return primary, ids


def threads_dir(vault: Path, cfg: dict, explicit_env: bool) -> Path | None:
    """Resolve the vault's conversations folder across fresh, legacy and custom installs."""
    cfg_conv = config_conversations(cfg)
    candidates: list[str] = []
    if config_applies(vault, cfg, explicit_env):
        candidates.append(cfg_conv or DEFAULT_THREADS)
    for name in (DEFAULT_THREADS, LEGACY_THREADS, cfg_conv):
        if name and name not in candidates:
            candidates.append(name)
    for name in candidates:
        folder = vault / name
        if folder.is_dir():
            return folder
    return None


def front_matter(text: str) -> tuple[dict, str]:
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not m:
        return {}, text
    fm = {}
    for line in m.group(1).split("\n"):
        if ":" in line and not line.startswith((" ", "\t", "-")):
            k, v = line.split(":", 1)
            raw = v.strip()
            if raw.startswith('"') and raw.endswith('"'):
                try:
                    raw = json.loads(raw)
                except ValueError:
                    raw = raw.strip('"')
            fm[k.strip()] = raw
    return fm, text[m.end():]


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def iso(value: str, tz: ZoneInfo) -> datetime | None:
    try:
        t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.astimezone(tz)


def names_list(value: str) -> list[str]:
    return [n.strip().strip("\"'").lower() for n in value.strip("[]").split(",") if n.strip()]


def map_keys(value: str) -> list[str]:
    out = []
    for pair in value.strip("{}").split(","):
        k, sep, _ = pair.partition(":")
        if sep and k.strip():
            out.append(k.strip().strip("\"'").lower())
    return out


def thread_messages(vault: Path, tz: ZoneInfo, cfg: dict | None = None,
                    explicit_env: bool = False) -> list[dict]:
    if cfg is None:
        cfg, explicit_env = load_config()
    folder = threads_dir(vault, cfg, explicit_env)
    files = sorted(folder.glob("*.md")) if folder and folder.is_dir() else []
    use_cfg_owner = config_applies(vault, cfg, explicit_env)
    primary_owner, owner_ids = config_owner_ids(cfg) if use_cfg_owner else ("owner", set())
    parsed, agents = [], set()
    for f in files:
        text = read(f)
        fm, _ = front_matter(text)
        agents.update(names_list(fm.get("members", "")))
        default_agent = fm.get("default", "").strip().strip("\"'").lower()
        if default_agent:
            agents.add(default_agent)
        for key in ("engines", "models", "efforts"):
            agents.update(map_keys(fm.get(key, "")))
        parsed.append((f, fm, text))
    out = []
    for f, fm, text in parsed:
        rel = str(f.relative_to(vault))
        title = fm.get("title") or f.stem
        heads = list(HEADER.finditer(text))
        for i, h in enumerate(heads):
            end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
            try:
                meta = json.loads(h.group(2))
            except ValueError:
                continue
            at = iso(str(meta.get("at") or ""), tz)
            if at is None or meta.get("kind") == "system":
                continue
            fallback_who = h.group(1).split(" · ", 1)[0].strip()
            who = str(meta.get("author") or fallback_who).lower()
            if who == "system":
                continue
            is_own = (who in owner_ids) if use_cfg_owner else (who not in agents)
            if use_cfg_owner and is_own:
                who = primary_owner
            body = text[h.end():end].strip()
            if meta.get("reply_to") and body.startswith(QUOTE_PREFIX):
                body = body.partition("\n")[2].strip()
            out.append({"at": at, "who": who, "owner": is_own, "source": "thread",
                        "where": title, "file": rel, "id": meta.get("id"),
                        "text": body})
        if heads:
            continue
        turns = list(OLD_TURN.finditer(text))  # sessions kept from before threads
        for i, h in enumerate(turns):
            end = turns[i + 1].start() if i + 1 < len(turns) else len(text)
            at = iso(h.group(2), tz)
            who = h.group(1).lower()
            if at is None or who == "system":
                continue
            is_own = who == "user"
            out.append({"at": at, "who": primary_owner if is_own else who, "owner": is_own,
                        "source": "thread", "where": title, "file": rel, "id": None,
                        "text": text[h.end():end].strip()})
    # one name for the owner, the one their threads use
    if not use_cfg_owner:
        named = Counter(m["who"] for m in out if m["owner"] and m["who"] != "owner")
        if named:
            name = named.most_common(1)[0][0]
            for m in out:
                if m["who"] == "owner":
                    m["who"] = name
    return out


def _scan_import_lines(body: str) -> list[tuple[int, int, str, str | None]]:
    """Find `**Name**` / `**Name** · YYYY-MM-DD HH:MM` lines outside fenced code blocks.
    Returns (start, end, name, timestamp_or_none) offsets in `body`."""
    hits: list[tuple[int, int, str, str | None]] = []
    fence_char = ""
    fence_len = 0
    pos = 0
    for raw_line in body.splitlines(keepends=True):
        line = raw_line.rstrip("\r\n")
        start = pos
        end = pos + len(raw_line)
        pos = end
        if fence_char:
            stripped = line.lstrip(" ")
            indent = len(line) - len(stripped)
            if (indent <= 3 and stripped.startswith(fence_char * fence_len)
                    and stripped.rstrip(" \t").strip(fence_char) == ""):
                fence_char = ""
                fence_len = 0
            continue
        fm = FENCE_OPEN.match(line)
        if fm and not (fm.group(1)[0] == "`" and "`" in fm.group(2)):
            fence_char = fm.group(1)[0]
            fence_len = len(fm.group(1))
            continue
        m = IMPORT_LINE.match(line)
        if m:
            hits.append((start, end, m.group(1).strip(), m.group(2)))
    return hits


def import_messages(vault: Path, tz: ZoneInfo) -> list[dict]:
    """Pages written by `inspect_export.py unpack`: a `**Name** · date time` line
    before each message, already in the zone the owner gave when unpacking."""
    out = []
    root = vault / IMPORTS
    if not root.is_dir():
        return out
    for f in sorted(root.rglob("*.md")):
        text = read(f)
        fm, body = front_matter(text)
        source = fm.get("source", "")
        if " export" not in source or "unpacked_sha256" not in fm or "year" in fm:
            continue
        service = source.split(" export")[0].strip() or f.relative_to(root).parts[0]
        assistant = service if service != "AI" else "Assistant"
        title = (re.search(r"^# (.+)$", body, re.M) or [None, f.stem])[1]
        candidates = _scan_import_lines(body)
        dated_owners = {who for _s, _e, who, ts in candidates if ts and who != assistant}
        # Keep every dated turn, plus undated speaker headers (`**ChatGPT**`, `**Me**`)
        # as span boundaries so an undated message never bleeds into the previous turn.
        marks = [(s, e, who, ts) for s, e, who, ts in candidates
                 if ts or who == assistant or who in dated_owners]
        for i, (_s, end_hdr, who, ts) in enumerate(marks):
            if not ts:
                continue
            end = marks[i + 1][0] if i + 1 < len(marks) else len(body)
            at = datetime.strptime(ts, "%Y-%m-%d %H:%M").replace(tzinfo=tz)
            out.append({"at": at, "who": who.lower(), "owner": who != assistant,
                        "source": "import:" + service, "where": title,
                        "file": str(f.relative_to(vault)), "id": None,
                        "text": body[end_hdr:end].strip()})
    return out


ATTACHED = re.compile(r"\n*Attached to this message \(files on disk[^)]*\):.*\Z", re.S)


def without_repeats(msgs: list[dict]) -> tuple[list[dict], int]:
    """The same words by the same speaker in the same minute are one message
    (an archive brought twice, a session kept in two files). One copy may
    carry a note of its attachments and the other not; a copy with an id wins."""
    kept: dict[tuple, list[str]] = {}
    out, dropped = [], 0
    for m in sorted(msgs, key=lambda m: (m["at"], m["id"] is None,
                                         not bool(ATTACHED.search(m["text"])), m["file"])):
        note = ATTACHED.search(m["text"])
        files = note.group(0).strip() if note else ""
        words = " ".join(ATTACHED.sub("", m["text"]).split())
        key = (m["who"], m["at"].strftime("%Y-%m-%d %H:%M"),
               hashlib.sha1(words.encode("utf-8")).hexdigest())
        twins = kept.setdefault(key, [])
        if any(not files or not t or files == t for t in twins):
            dropped += 1
            continue
        twins.append(files)
        out.append(m)
    return out, dropped


def counts(msgs: list[dict], dropped: int, tz_name: str) -> dict:
    own = [m for m in msgs if m["owner"]]
    days = Counter(m["day"] for m in own)
    words = Counter()
    for m in own:
        words[m["at"][:7]] += len(WORD.findall(m["text"]))
    first, last = (msgs[0]["day"], msgs[-1]["day"]) if msgs else (None, None)
    span = (datetime.fromisoformat(last) - datetime.fromisoformat(first)).days + 1 if msgs else 0
    return {
        "time_zone": tz_name,
        "from": first, "to": last, "days_in_span": span,
        "messages": len(msgs), "repeats_removed": dropped,
        "by_source": dict(Counter(m["source"] for m in msgs).most_common()),
        "by_speaker": dict(Counter(m["who"] for m in msgs).most_common()),
        "owner_messages": len(own),
        "owner_words": sum(words.values()),
        "owner_days_spoken": len(days),
        "owner_messages_by_month": dict(sorted(Counter(m["at"][:7] for m in own).items())),
        "owner_words_by_month": dict(sorted(words.items())),
        "owner_messages_by_hour": {str(h): c for h, c in sorted(Counter(int(m["at"][11:13]) for m in own).items())},
        "owner_messages_by_weekday": dict(Counter(
            datetime.fromisoformat(m["at"]).strftime("%A") for m in own).most_common()),
        "owner_busiest_days": dict(days.most_common(10)),
        "owner_first_message": own[0]["at"] if own else None,
        "conversations": len({(m["source"], m["file"]) for m in msgs}),
    }


def find_vault(given: str | None, cfg: dict | None = None,
               explicit_env: bool = False) -> Path:
    if given:
        return Path(given).expanduser().resolve()
    if cfg is None:
        cfg, explicit_env = load_config()
    here = Path(__file__).resolve()
    # Installed path: <vault>/<system>/Loam/skills/their-year/record.py
    if (len(here.parents) >= 5
            and here.parents[1].name == "skills"
            and here.parents[2].name == "Loam"):
        cand = here.parents[4]
        if threads_dir(cand, cfg, explicit_env) or (cand / IMPORTS).is_dir():
            return cand
    for p in here.parents:
        if threads_dir(p, cfg, explicit_env):
            return p
    paths = cfg.get("paths") if isinstance(cfg.get("paths"), dict) else {}
    if paths.get("vault"):
        cand = Path(str(paths["vault"])).expanduser().resolve()
        if cand.is_dir():
            return cand
    sys.exit("record.py: cannot find the vault from here; pass --vault PATH")


def build(args) -> int:
    try:
        tz = ZoneInfo(args.tz)
    except Exception:
        sys.exit(f"record.py: {args.tz!r} is not a time zone name (like America/Chicago)")
    cfg, explicit_env = load_config()
    vault = find_vault(args.vault, cfg, explicit_env)
    msgs = thread_messages(vault, tz, cfg, explicit_env)
    owner_hits = Counter(m["who"] for m in msgs if m["owner"]).most_common(1)
    if owner_hits:
        owner = owner_hits[0][0]
    elif config_applies(vault, cfg, explicit_env):
        owner = config_owner_ids(cfg)[0]
    else:
        owner = "owner"
    imported = import_messages(vault, tz)
    for m in imported:
        if m["owner"]:
            m["who"] = owner
    msgs += imported
    if args.year:
        msgs = [m for m in msgs if m["at"].year == args.year]
    msgs, dropped = without_repeats(msgs)
    for m in msgs:
        m["day"] = m["at"].strftime("%Y-%m-%d")
        m["at"] = m["at"].isoformat(timespec="minutes")
    out = Path(args.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "record.jsonl", "w", encoding="utf-8") as fh:
        for m in msgs:
            fh.write(json.dumps({k: m[k] for k in ("at", "day", "who", "owner", "source", "where", "file", "id", "text")},
                                ensure_ascii=False) + "\n")
    c = counts(msgs, dropped, args.tz)
    (out / "counts.json").write_text(json.dumps(c, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(c, indent=1, ensure_ascii=False))
    print(f"\nwrote {out / 'record.jsonl'} and {out / 'counts.json'}", file=sys.stderr)
    return 0


def find(args) -> int:
    path = Path(args.out).expanduser() / "record.jsonl"
    if not path.is_file():
        sys.exit(f"record.py: no {path}; run `build` first")
    try:
        rx = re.compile(args.regex, re.I)
    except re.error as e:
        sys.exit(f"record.py: bad pattern: {e}")
    shown = total = 0
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            m = json.loads(line)
            if args.who == "owner" and not m["owner"] or args.who == "agents" and m["owner"]:
                continue
            hits = list(rx.finditer(m["text"]))
            if not hits:
                continue
            total += len(hits)
            if shown >= args.max:
                continue
            shown += 1
            h = hits[0]
            a, b = max(0, h.start() - args.around), min(len(m["text"]), h.end() + args.around)
            cut = " ".join(m["text"][a:b].split())
            tag = f" {m['id']}" if m["id"] else ""
            print(f"{m['at'][:16].replace('T', ' ')}  {m['who']}  [{m['source']}] {m['where']}{tag}\n    "
                  f"{'…' if a else ''}{cut}{'…' if b < len(m['text']) else ''}")
    print(f"\n{total} matches; {shown} messages shown", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="One dated record of the owner's year.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="write record.jsonl and counts.json")
    b.add_argument("--tz", required=True, help="the owner's time zone, like America/Chicago")
    b.add_argument("--year", type=int, help="keep only this year (in the owner's zone)")
    b.add_argument("--vault", help="the vault's folder; found from this file's place when left out")
    b.add_argument("--out", default=".", help="where to write; keep it in your workspace")
    b.set_defaults(fn=build)
    f = sub.add_parser("find", help="search the record")
    f.add_argument("regex")
    f.add_argument("--who", choices=["owner", "agents", "all"], default="owner")
    f.add_argument("--out", default=".")
    f.add_argument("--max", type=int, default=40)
    f.add_argument("--around", type=int, default=160, help="characters shown on each side")
    f.set_defaults(fn=find)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
