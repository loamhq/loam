#!/usr/bin/env python3
"""Automatic work or personal detection (lib/loam_scope_detect.py), by causing it.

The classifier is a fixture: nothing is asked of any model.

Run: python3 tests/run-all test_scope_detect.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import loam_scope_detect as sd  # noqa: E402
import loam_threads as threads  # noqa: E402
import loam_work_scope as ws  # noqa: E402

results: list[bool] = []
AGENT = threads.roster()[0]


def check(label, got, want):
    ok = got == want
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label:<78}" + ("" if ok else f" got={got!r} want={want!r}"))


class Asker:
    """A classifier that answers from a script and counts its calls."""
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, title, texts):
        self.calls.append((title, texts))
        return self.answers.pop(0) if self.answers else None


def new(title="T"):
    return threads.create(AGENT, title)["id"]


def say(tid, text):
    threads.append(tid, "owner", text, kind="message")


def state(tid):
    meta = threads.read(tid)[0]
    return (meta["scope"], meta["scope_by"], meta["scope_clean"])


def main():
    print("parse")
    check("WORK parses", sd.parse(" WORK.\n"), "work")
    check("anything else is personal", [sd.parse(x) for x in ("PERSONAL", "work or personal", "", None, "Maybe")],
          ["personal"] * 5)

    print("a fresh work thread")
    t = new("CommerceOS orders")
    say(t, "Fix the Basalam checkout")
    ask = Asker("WORK")
    sd.detect(t, runner=ask)
    check("first message judged work, thread auto-work and clean", state(t), ("work", "auto", True))
    check("one call, title and the message only", ask.calls, [("CommerceOS orders", ["Fix the Basalam checkout"])])
    check("verified work", ws.verified_work(threads.read(t)[0]), True)
    check("nothing new: no second call", sd.detect(t, runner=ask), None)
    check("...and no call was made", len(ask.calls), 1)
    say(t, "Now the merchant dashboard")
    sd.detect(t, runner=Asker("WORK"))
    check("a later work message keeps it work", state(t), ("work", "auto", True))

    print("a thread that turns personal")
    say(t, "Also log my lunch")
    sd.detect(t, runner=Asker("PERSONAL"))
    check("personal message: the thread turns personal and unclean", state(t), ("personal", "auto", False))
    say(t, "Back to the Basalam API")
    ask = Asker("WORK")
    sd.detect(t, runner=ask)
    check("a later work message does not make the earlier personal one readable", state(t), ("personal", "auto", False))
    check("...and costs no call", ask.calls, [])
    check("...so it is not verified work", ws.verified_work(threads.read(t)[0]), False)

    print("failures and doubt")
    u = new()
    say(u, "something")
    sd.detect(u, runner=Asker(None))
    check("no answer: personal this turn", state(u)[:2], ("personal", "auto"))
    check("...and the message is still unjudged", sd.unjudged(threads.read(u)[0], threads.read(u)[1]) != [], True)
    sd.detect(u, runner=Asker("WORK"))
    check("...asked again at the next turn, it can still be work", state(u), ("work", "auto", True))

    print("the owner's word")
    o = new()
    threads.update(o, scope="personal")
    say(o, "Basalam stuff")
    ask = Asker("WORK")
    check("owner-set scope: no detection", (sd.detect(o, runner=ask), ask.calls), (None, []))
    check("...and it stands, as the owner's", state(o)[:2], ("personal", "owner"))
    threads.update(o, scope=None)
    check("cleared: detection may start again", threads.read(o)[0]["scope_by"], None)
    sd.detect(o, runner=Asker("WORK"))
    check("...judging the whole record", state(o), ("work", "auto", True))
    try:
        threads.set_auto_scope(o, "personal", checked=None, clean=False)
        threads.update(o, scope="work", scope_confirmed=True)
        check("owner marks it work: owner's", state(o)[:2], ("work", "owner"))
    except threads.ThreadError as exc:
        check("owner marks it work", str(exc), "")
    check("auto cannot overwrite the owner", threads.set_auto_scope(o, "personal", checked=None, clean=False), None)

    print("a long unjudged history")
    m = new()
    for i in range(sd.MAX_MESSAGES + 1):
        say(m, f"msg {i}")
    ask = Asker("WORK")
    sd.detect(m, runner=ask)
    check("more unjudged messages than are judged: personal, no call", (state(m), ask.calls),
          (("personal", "auto", False), []))

    failed = results.count(False)
    print(f"\n{len(results) - failed}/{len(results)} checks passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
