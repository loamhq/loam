#!/usr/bin/env python3
"""Verify @mention exclusions across parser unit checks, owner messages, agent replies, and external posts."""

import asyncio
import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp())
os.environ["LOAM_VAULT"] = str(TMP / "vault")
os.environ["LOAM_AI_LABS"] = str(TMP / "ai-labs")
os.environ["LOAM_THREADS_STATE"] = str(TMP / "state")
for who in ("ada", "iris", "juno"):
    (TMP / "ai-labs" / who).mkdir(parents=True)
    (TMP / "ai-labs" / who / "agent.json").write_text(
        json.dumps({"name": who.capitalize()}))
(TMP / "vault" / "15_CONVERSATIONS").mkdir(parents=True)
(TMP / "vault" / "00_INBOX" / "from-agents").mkdir(parents=True)

sys.path.insert(0, str(AGENTS / "lib"))
import loam_broker as cfg  # noqa: E402
cfg.memory = lambda: {"available": None, "cgroup_room": None,
                      "reserve": cfg.MEMORY_RESERVE_MB}
import loam_threads as threads  # noqa: E402

cfg.roster = threads.roster
cfg.roster_cards = lambda: [{"id": p} for p in threads.roster()]

loader = importlib.machinery.SourceFileLoader(
    "session_broker", str(AGENTS / "bin" / "session-broker"))
spec = importlib.util.spec_from_loader(loader.name, loader)
broker_mod = importlib.util.module_from_spec(spec)
loader.exec_module(broker_mod)

results = []


def check(label, got, want):
    ok = got == want
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label:66} got={got!r}")
    if not ok:
        print(f"      wanted {want!r}")


class FakeWriter:
    def __init__(self):
        self.chunks = []

    def write(self, data):
        self.chunks.append(data)

    async def drain(self):
        return None

    def json(self):
        text = b"".join(self.chunks).decode()
        return int(text.split()[1]), json.loads(text.split("\r\n\r\n", 1)[1])


class FakeSession:
    n = 0

    def __init__(self, agent, provider, sid):
        self.agent, self.provider = agent, provider
        self.id = sid
        self.subs = set()
        self.prompts = []

    def save(self):
        pass

    def watch(self, q):
        self.subs.add(q)

    def unwatch(self, q):
        self.subs.discard(q)

    async def send_message(self, text):
        self.prompts.append(text)
        reply = self.replies.pop(0) if self.replies else f"{self.agent} here"
        for ev in (
            {"type": "assistant", "parent_tool_use_id": None,
             "message": {"content": [{"type": "text", "text": reply}]}},
            {"type": "result", "parent_tool_use_id": None},
        ):
            for q in list(self.subs):
                q.put_nowait(ev)
        return 1


class FakeBroker:
    def __init__(self):
        self.sessions = {}
        self.starts = []
        self.replies = {}

    async def start_session(self, agent, session_id=None, resume=False, provider=None):
        self.starts.append((agent, session_id, resume, provider))
        if session_id and session_id in self.sessions:
            return self.sessions[session_id]
        FakeSession.n += 1
        s = FakeSession(agent, provider, f"s{FakeSession.n}")
        s.replies = self.replies.setdefault(agent, [])
        self.sessions[s.id] = s
        return s


async def call(server, method, path, payload=None, params=None):
    w = FakeWriter()
    try:
        await server.route(method, path, params or {}, payload or {}, w)
    except (broker_mod.BrokerError, threads.ThreadError) as exc:
        return exc.status, {"error": exc.message}
    return w.json()


async def settle(server, tid):
    for _ in range(100):
        await asyncio.sleep(0.01)
        if server.threads.settled(tid):
            return


def test_parser_unit():
    # Fenced blocks of any kind: visual, html, generic, tilde, longer fence, unclosed fence
    visual = 'Mockup:\n```visual\n<div>@Ada @Iris have a look at this</div>\n```\nDone.'
    check("fenced visual block ignored", threads.mentions(visual), [])

    html_fence = '```html\n<p>@Iris</p>\n```'
    check("fenced html block ignored", threads.mentions(html_fence), [])

    bare_fence = '```\n@Iris\n```'
    check("bare backtick fence ignored", threads.mentions(bare_fence), [])

    tilde_fence = '~~~text\n@Iris\n~~~'
    check("tilde fence ignored", threads.mentions(tilde_fence), [])

    nested_fence = '````markdown\n```\n@Iris\n```\nstill inside @Juno\n````'
    check("four-backtick fence containing three-backtick fence ignored",
          threads.mentions(nested_fence), [])

    unclosed_fence = '```visual\n<div>@Iris</div>'
    check("unclosed fenced block ignored", threads.mentions(unclosed_fence), [])

    indented_fence = '- item\n  ```js\n  // @Iris\n  ```'
    check("fenced block indented inside a list ignored",
          threads.mentions(indented_fence), [])

    around_fence = '@Ada check this:\n```visual\n@Iris\n```\nAnd @Juno too.'
    check("mentions before and after a fence still work",
          threads.mentions(around_fence), ["ada", "juno"])

    # Inline code
    check("inline code ignored", threads.mentions("Use `@Iris` to tag her."), [])
    check("multi-word inline code ignored",
          threads.mentions("Write `ask @Iris about it` here."), [])
    check("double-backtick inline code ignored",
          threads.mentions("Use `` `@Iris` `` in markdown."), [])
    check("multiline inline code in one paragraph ignored",
          threads.mentions("See `first\n@Iris` here."), [])
    check("unmatched backtick does not swallow a later mention",
          threads.mentions("don`t forget @Iris"), ["iris"])
    check("unmatched backtick does not cross a blank line",
          threads.mentions("first `para\n\n@Iris hello `"), ["iris"])
    check("inline code beside real mention keeps only the real one",
          threads.mentions("Use `@Iris` when talking to @Juno."), ["juno"])

    # Markdown blockquotes
    check("single-line blockquote ignored",
          threads.mentions("> @Iris have a look"), [])
    check("tight blockquote without space ignored",
          threads.mentions(">@Iris have a look"), [])
    check("nested blockquote ignored",
          threads.mentions("> > @Iris have a look"), [])
    check("multi-line blockquote with lazy continuation ignored",
          threads.mentions("> Someone wrote\n@Iris on the next line"), [])
    check("callout blockquote ignored",
          threads.mentions("> [!note] Ask @Iris\n> Body @Juno"), [])
    check("prose after blank line ending a blockquote still mentions",
          threads.mentions("> @Iris quoted\n\n@Juno please check"), ["juno"])
    check("unclosed fence inside blockquote does not swallow later prose",
          threads.mentions("> ```\n> @Iris\n\n@Juno please check"), ["juno"])
    check("fence immediately after blockquote still parses cleanly",
          threads.mentions("> quoted\n```visual\n@Iris\n```\n@Juno please check"),
          ["juno"])

    # Direct quotation marks (straight double, straight single, curly double, curly single)
    check("straight double quotes ignored",
          threads.mentions('My drawing had "@Iris" in it'), [])
    check("straight single quotes ignored",
          threads.mentions("My drawing had '@Iris' in it"), [])
    check("curly double quotes ignored",
          threads.mentions("My drawing had \u201c@Iris\u201d in it"), [])
    check("curly single quotes ignored",
          threads.mentions("My drawing had \u2018@Iris\u2019 in it"), [])
    check("punctuation inside closing quote ignored",
          threads.mentions('She wrote "@Iris." and "@Juno," in prose'), [])
    check("quoted name followed by punctuation outside quote ignored",
          threads.mentions('Did it say "@Iris"?'), [])
    check("bold quoted name ignored",
          threads.mentions('It had **"@Iris"** in bold'), [])
    check("quoted name beside real mention keeps only the real one",
          threads.mentions('My drawing had "@Iris" in it, @Iris can you check?'),
          ["iris"])

    # Plain prose, start-of-line, apostrophes, punctuation
    check("plain prose mention works",
          threads.mentions("Could @Iris take a look?"), ["iris"])
    check("start-of-message mention works",
          threads.mentions("@Iris please take a look"), ["iris"])
    check("start-of-line mention works",
          threads.mentions("First line.\n@Iris please take a look"), ["iris"])
    check("apostrophes around prose do not hide a real mention",
          threads.mentions("Ada's note says @Iris isn't busy"), ["iris"])
    check("possessive mention still works",
          threads.mentions("@Iris's note is ready"), ["iris"])
    check("parenthesized and bold mentions still work",
          threads.mentions("Ask (@Iris) and **@Juno**"), ["iris", "juno"])
    check("email address still ignored",
          threads.mentions("send to test@iris.example"), [])

    # mentions_all uses the exact same exclusions
    check("mentions_all in plain prose works",
          threads.mentions_all("Hey @all, update"), True)
    check("mentions_all @everyone works",
          threads.mentions_all("@everyone check in"), True)
    check("mentions_all ignores fenced visual block",
          threads.mentions_all("```visual\n@all\n```"), False)
    check("mentions_all ignores inline code",
          threads.mentions_all("Type `@all` or `@everyone`"), False)
    check("mentions_all ignores blockquote",
          threads.mentions_all("> @everyone"), False)
    check("mentions_all ignores quotation marks",
          threads.mentions_all('Don\'t use "@all", \'@everyone\', or \u201c@all\u201d'), False)


async def test_engine_end_to_end():
    server = broker_mod.Server.__new__(broker_mod.Server)
    fake = FakeBroker()
    server.broker = fake
    server.threads = broker_mod.loam_thread_engine.ThreadEngine(fake)

    # 1. Agent reply cases: Ada replies with every excluded form of @Iris.
    #    Iris must NEVER be added as a member or woken.
    status, row = await call(server, "POST", "/v1/threads", {"persona": "ada"})
    tid = row["id"]
    assert status == 201

    excluded_cases = [
        ("fenced visual block",
         'Here is the mock:\n```visual\n<div>@Ada @Iris have a look at this</div>\n```'),
        ("other fenced block (html)",
         '```html\n<p>@Iris</p>\n```'),
        ("tilde fenced block",
         '~~~\n@Iris\n~~~'),
        ("inline code",
         'The mockup contained `@Iris` in text.'),
        ("markdown blockquote",
         '> @Iris have a look at this'),
        ("straight double quotes",
         'My drawing had "@Iris" in it.'),
        ("straight single quotes",
         "My drawing had '@Iris' in it."),
        ("curly double quotes",
         'My drawing had \u201c@Iris\u201d in it.'),
    ]
    for label, reply_text in excluded_cases:
        fake.replies.setdefault("ada", [])[:] = [reply_text]
        await call(server, "POST", f"/v1/threads/{tid}/messages",
                   {"text": f"trigger {label}"})
        await settle(server, tid)
        meta, msgs, _ = threads.read(tid)
        iris_starts = [s for s in fake.starts if s[0] == "iris"]
        check(f"agent reply ({label}): iris not joined",
              "iris" in meta["members"], False)
        check(f"agent reply ({label}): iris not woken",
              len(iris_starts), 0)

    # 2. Owner message cases: owner sends excluded forms of @Iris (and @all)
    #    in a thread with default=ada. Only default (ada) answers; iris is never added or woken.
    for label, owner_text in excluded_cases:
        before_ada = len([s for s in fake.starts if s[0] == "ada"])
        fake.replies.setdefault("ada", [])[:] = ["ack"]
        await call(server, "POST", f"/v1/threads/{tid}/messages",
                   {"text": owner_text})
        await settle(server, tid)
        meta, _, _ = threads.read(tid)
        iris_starts = [s for s in fake.starts if s[0] == "iris"]
        after_ada = len([s for s in fake.starts if s[0] == "ada"])
        check(f"owner message ({label}): iris not joined or woken, default answers",
              ("iris" in meta["members"], len(iris_starts), after_ada > before_ada),
              (False, 0, True))

    # 3. External agent post (/posted) with excluded mentions does not join or wake Iris.
    ext_msg = threads.append(tid, "ada",
                             'Posted note with "@Iris" and `@Iris`.\n\n> @Iris\n\n```visual\n@Iris\n```')
    status, body = await call(server, "POST", f"/v1/threads/{tid}/posted",
                              {"message": ext_msg["id"], "by": "ada"})
    await settle(server, tid)
    meta, _, _ = threads.read(tid)
    check("external post with excluded mentions wakes nobody",
          (status, body.get("woke"), "iris" in meta["members"],
           len([s for s in fake.starts if s[0] == "iris"])),
          (200, [], False, 0))

    # 4. Plain prose @Iris from agent reply DOES bring Iris in and wake her.
    fake.replies.setdefault("ada", [])[:] = ["Can @Iris take a look at this?"]
    fake.replies.setdefault("iris", [])[:] = ["Sure, looking now."]
    await call(server, "POST", f"/v1/threads/{tid}/messages",
               {"text": "ask her for real"})
    await settle(server, tid)
    meta, _, _ = threads.read(tid)
    check("agent reply plain prose @Iris joins and wakes iris",
          ("iris" in meta["members"], len([s for s in fake.starts if s[0] == "iris"])),
          (True, 1))

    # 5. Start-of-line @Juno from owner message DOES bring Juno in and wake her.
    fake.replies.setdefault("juno", [])[:] = ["On it."]
    await call(server, "POST", f"/v1/threads/{tid}/messages",
               {"text": "Context first.\n@Juno please review."})
    await settle(server, tid)
    meta, _, _ = threads.read(tid)
    check("owner message start-of-line @Juno joins and wakes juno",
          ("juno" in meta["members"], len([s for s in fake.starts if s[0] == "juno"])),
          (True, 1))


async def main():
    test_parser_unit()
    await test_engine_end_to_end()


asyncio.run(main())
print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
