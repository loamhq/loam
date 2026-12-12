"""Automatic work or personal detection for a thread (2026-12-12).

The owner should not have to mark threads (``lib/loam_work_scope.py`` keeps
the boundary: work-only models run only where the work is verified). When the
owner has not set a thread's scope, what he writes decides it.

How it behaves, and why:

- **Per message for routing.** Before a turn chooses its model, the owner
  messages not yet judged are judged once, in one small call. The verdict is
  the thread's label from then on (shown as automatic, one tap to correct).
- **One-way for history.** A work-only model reads the thread's history. So
  a thread is auto-work only while *every* owner message in it has been
  judged work. One personal, unsure or unjudged message and the thread is
  personal for good (until the owner sets it, or clears his mark so detection
  starts the record again): a later work message does not make the earlier
  personal ones readable by Basalam's tokens. The cost is that a mixed thread
  stays personal and one tap by the owner makes it work.
- **Unsure means personal.** A failed, slow or unparseable call too.
- **Never on a work-only model.** The call is an official Claude Haiku (the
  one that titles transcripts), given the thread's title and at most the
  last few unjudged owner messages, cut short; it answers one word.
"""

from __future__ import annotations

import os
import subprocess

import loam_config as lc
import loam_transcript as transcript
import loam_work_scope as work_scope

TIMEOUT_S = 25
MAX_MESSAGES = 6      # unjudged owner messages judged at once; more = not clean
MAX_CHARS = 600       # per message

PROMPT = """You sort a chat thread into WORK or PERSONAL for {owner}.
WORK: his job at Basalam / Salam Group, CommerceOS, setting up Loam for that work, shop and merchant infrastructure, Basalam's apps and code.
PERSONAL: his health, food log, family, private money, his own side projects that are not Basalam's, anything else, anything mixed, anything you are unsure of.
Reply with exactly one word, WORK or PERSONAL. Choose WORK only if every message below is plainly work.

Thread title: {title}
<messages>
{messages}
</messages>"""


def owner_messages(msgs: list[dict]) -> list[dict]:
    return [m for m in msgs if lc.is_owner(m.get("author")) and m.get("kind") != "system"]


def unjudged(meta: dict, msgs: list[dict]) -> list[dict]:
    """The owner's messages after the last one judged."""
    import loam_threads as threads  # noqa: PLC0415
    mine = owner_messages(msgs)
    last = meta.get("scope_checked")
    if not last:
        return mine
    n = threads._num(last)
    return [m for m in mine if threads._num(m["id"]) > n]


def parse(answer: str | None) -> str:
    """``work`` only for a reply that is exactly WORK; anything else personal."""
    word = (answer or "").strip().strip(".\"'* \n").upper()
    return work_scope.WORK if word == "WORK" else work_scope.PERSONAL


def ask(title: str, texts: list[str]) -> str | None:
    """The verdict, or None when the call did not answer."""
    if os.environ.get("LOAM_OFFLINE"):
        return None  # the sealed suite asks nothing of any model
    token = transcript._oauth_token()  # the wake token when there is one, else the CLI's own login
    body = "\n---\n".join(t[:MAX_CHARS] for t in texts)
    prompt = PROMPT.format(owner=lc.OWNER_NAME, title=(title or "")[:120], messages=body)
    env = dict(os.environ)
    if token:
        env["CLAUDE_CODE_OAUTH_TOKEN"] = token
    env[transcript.PROBE_ENV_VAR] = "1"
    try:
        transcript.TITLER_CWD.mkdir(parents=True, exist_ok=True)
        done = subprocess.run(
            [transcript.CLAUDE_BIN, "-p", prompt, "--model", transcript.TITLE_MODEL,
             "--no-session-persistence",
             "--disallowed-tools", "Read", "Glob", "Grep", "Task", "WebFetch",
             "WebSearch", "Bash", "Write", "Edit"],
            cwd=str(transcript.TITLER_CWD), env=env, capture_output=True, text=True,
            check=False, timeout=TIMEOUT_S, stdin=subprocess.DEVNULL)
    except (subprocess.SubprocessError, OSError):
        return None
    return done.stdout if done.returncode == 0 and done.stdout.strip() else None


def detect(thread_id: str, *, runner=ask) -> tuple[dict, dict] | None:
    """Judge the thread's unjudged owner messages and record the verdict.
    ``(before, after)`` metadata when something was judged, None when there
    was nothing to do (owner-set scope, no new owner message)."""
    import loam_threads as threads  # noqa: PLC0415
    meta, msgs, _ = threads.read(thread_id)
    if meta.get("scope") and meta.get("scope_by") != "auto":
        return None
    new = unjudged(meta, msgs)
    if not new:
        return None
    first = not meta.get("scope_checked")
    # Clean so far: every earlier owner message was judged work. A record
    # with no judgement yet is clean only if nothing was said before.
    clean = meta.get("scope_clean") is True or (first and len(new) == len(owner_messages(msgs)))
    if len(new) > MAX_MESSAGES:
        clean = False
    if not clean:
        # Something unjudged or not work is already in the record: personal,
        # and no call to pay for.
        return threads.set_auto_scope(thread_id, work_scope.PERSONAL,
                                      checked=new[-1]["id"], clean=False)
    raw = runner(meta.get("title") or "", [m.get("text") or "" for m in new])
    if raw is None:
        # No answer judges nothing: this turn runs personal, the messages
        # stay unjudged and the next turn asks again.
        return threads.set_auto_scope(thread_id, work_scope.PERSONAL, checked=None,
                                      clean=True)
    verdict = parse(raw)
    source = meta.get("branched_from")
    if verdict == work_scope.WORK and source:
        # A branch is handed the window it came from: only a work source.
        try:
            parent, _, _ = threads.read(source)
        except Exception:  # noqa: BLE001
            parent = None
        if work_scope.scope_of(parent) != work_scope.WORK:
            verdict = work_scope.PERSONAL
    return threads.set_auto_scope(thread_id, verdict, checked=new[-1]["id"],
                                  clean=verdict == work_scope.WORK)
