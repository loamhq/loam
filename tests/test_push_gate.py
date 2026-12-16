"""Check outgoing identities and private names, plus job replay after a rewrite of main."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))
import loam_engineer as eng  # noqa: E402
import loam_lock  # noqa: E402
import loam_push_trailers as pt  # noqa: E402
import loam_worktree as wt  # noqa: E402

fails = 0


def check(label: str, got, want) -> None:
    global fails
    ok = got == want
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label:66} {got!r}"
          + ("" if ok else f"\n      wanted {want!r}"))


def git(repo: Path, *args: str, who: str | None = None) -> str:
    ident = ["-c", f"user.name={who}", "-c", f"user.email={who}@x"] if who else []
    return subprocess.run(["git", "-C", str(repo), *ident, *args],
                          capture_output=True, text=True, check=True).stdout.strip()


root = Path(tempfile.mkdtemp(prefix="loam-gate-test-"))
saved = (wt.WORKTREES, loam_lock.LOCK_DIR)
wt.WORKTREES = root / "worktrees"
loam_lock.LOCK_DIR = root / "locks"
os.environ.pop(loam_lock.LIVE_HELD_VAR, None)
NAME, EMAIL = "Demo engineer", "engineer+demo@noreply.local"


def make(name: str) -> tuple[eng.Project, Path]:
    origin = root / f"{name}.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    checkout = root / name
    subprocess.run(["git", "init", "-q", "-b", "main", str(checkout)], check=True)
    git(checkout, "config", "user.name", NAME)
    git(checkout, "config", "user.email", EMAIL)
    (checkout / "a.txt").write_text("a\n")
    git(checkout, "add", "-A")
    git(checkout, "commit", "-qm", "start")
    git(checkout, "remote", "add", "origin", str(origin))
    git(checkout, "push", "-q", "origin", "main")
    git(checkout, "fetch", "-q", "origin")
    project = eng.Project(name, checkout, root / f"{name}-jobs", platform=False,
                          record={"name": name, "checkout": str(checkout),
                                  "test_command": "true"})
    project.jobs.mkdir()
    return project, origin


def start(project: eng.Project, job_id: str) -> dict:
    job_dir = project.jobs / job_id
    job_dir.mkdir()
    return wt.setup(project, job_id, job_dir, None)


def commit(record: dict, name: str, text: str, msg: str | None = None,
           who: str | None = None) -> None:
    tree = Path(record["path"])
    (tree / name).parent.mkdir(parents=True, exist_ok=True)
    (tree / name).write_text(text)
    git(tree, "add", "-A")
    git(tree, "commit", "-qm", msg or f"add {name}", who=who)


def land(project: eng.Project, record: dict) -> tuple[dict, str]:
    result = wt.land(project, record, f"Land {record['branch']}")
    return result, wt.receipt_section(project, record["job"], result)


def origin_main(origin: Path) -> str:
    return git(origin, "rev-parse", "main")


try:
    # -- No gate: a project's own repository, as before.
    proj, origin = make("plain")
    r = start(proj, "20261116-100000-00000001")
    commit(r, "b.txt", "Somebody\n", who="someone-else")
    result, _ = land(proj, r)
    check("no gate: another identity's commit lands and is pushed",
          (result["state"], result["pushed"], origin_main(origin) == git(proj.root, "rev-parse", "main")),
          ("landed", True, True))

    # -- The gate on: identity.
    proj, origin = make("gated")
    deny = root / "deny"
    deny.write_text("# names\n\\bSecretname\\b\nbox-only-host\nallow docs/ok.md Secretname\n")
    git(proj.root, "config", "loam.pushGate", "true")
    git(proj.root, "config", "loam.pushDeny", str(deny))
    before = origin_main(origin)
    # A person's commit, made by hand on the checkout's main: held, and a
    # landing after it is held too (main moved other than by a landing).
    (proj.root / "hand.txt").write_text("by hand\n")
    git(proj.root, "add", "-A")
    git(proj.root, "commit", "-qm", "by hand", who="someone-else")
    hand = git(proj.root, "rev-parse", "main")
    r = start(proj, "20261116-100000-00000002")
    commit(r, "b.txt", "b\n")
    result, text = land(proj, r)
    check("gate: a hand commit by another identity is held, main lands here",
          (result["state"], isinstance(result["pushed"], str), origin_main(origin)),
          ("landed", True, before))
    check("gate: the receipt says the push was held, and by what",
          "held by the push gate" in text and "someone-else" in text, True)
    check("gate: the sweep's push is held the same way",
          wt.push_origin(proj).startswith("held by the push gate"), True)
    check("gate: the hand commit is never re-authored",
          git(proj.root, "merge-base", "--is-ancestor", hand, "main") == "", True)
    # Taken by hand (the person decided): origin has it, so it is not asked again.
    git(proj.root, "push", "-q", "origin", "main")

    # A job tree made before the checkout's identity was set: its commits
    # are the engineer's, re-authored at the landing, and pushed.
    r = start(proj, "20261116-100000-00000012")
    git(Path(r["path"]), "config", "user.name", "old-box")
    git(Path(r["path"]), "config", "user.email", "old@box")
    commit(r, "old-tree.txt", "from an old tree\n")
    first = git(Path(r["path"]), "rev-parse", "HEAD")
    first_tree = git(Path(r["path"]), "rev-parse", "HEAD^{tree}")
    first_date = git(Path(r["path"]), "log", "-1", "--format=%ad")
    result, text = land(proj, r)
    check("old tree: its commit is re-authored and pushed",
          (result["state"], result["pushed"], result.get("reauthored"),
           git(proj.root, "log", "-1", "--format=%an <%ae>|%cn <%ce>|%s", "main"),
           origin_main(origin) == git(proj.root, "rev-parse", "main")),
          ("landed", True, True, f"{NAME} <{EMAIL}>|{NAME} <{EMAIL}>|add old-tree.txt", True))
    check("old tree: same tree and author date, a new hash; the receipt says so",
          (git(proj.root, "rev-parse", "main^{tree}") == first_tree,
           git(proj.root, "log", "-1", "--format=%ad", "main") == first_date,
           git(proj.root, "rev-parse", "main") != first, "made again" in text),
          (True, True, True, True))

    # Only landing fast-forwards make an unpublished main eligible for re-authoring.
    tree = root / "pre-gate-tree"
    subprocess.run(["git", "clone", "-q", str(proj.root), str(tree)], check=True)
    (tree / "held.txt").write_text("held\n")
    git(tree, "add", "-A")
    git(tree, "commit", "-qm", "landed while the gate came on", who="old-box")
    git(proj.root, "fetch", "-q", str(tree), "main")
    git(proj.root, "merge", "--quiet", "--ff-only", "FETCH_HEAD")
    held = git(proj.root, "rev-parse", "main")
    check("landed earlier: the gate would hold it",
          bool(wt.push_gate(proj.root, origin_main(origin))), True)
    pushed = wt.push_origin(proj)
    check("landed earlier: the sweep's push re-authors it and pushes",
          (pushed, git(proj.root, "log", "-1", "--format=%an|%s", "main"),
           origin_main(origin) == git(proj.root, "rev-parse", "main"),
           git(proj.root, "rev-parse", "main^{tree}") == git(proj.root, "rev-parse", f"{held}^{{tree}}"),
           git(proj.root, "status", "--porcelain")),
          (True, f"{NAME}|landed while the gate came on", True, True, ""))
    check("landed earlier: a second push changes nothing",
          (wt.push_origin(proj),
           wt.reauthor_landed(proj.root, origin_main(origin), expected=(NAME, EMAIL))),
          (True, None))

    # Identity right, deny list clean: pushed.
    r = start(proj, "20261116-100000-00000003")
    commit(r, "c.txt", "plain words\n")
    result, _ = land(proj, r)
    check("gate: its own identity, nothing denied: pushed",
          (result["pushed"], origin_main(origin)), (True, git(proj.root, "rev-parse", "main")))

    # A denied word in an added line: refused at the landing, before main
    # has it, with a continuation that says what to rewrite.
    pushed = origin_main(origin)
    here = git(proj.root, "rev-parse", "main")
    r = start(proj, "20261116-100000-00000004")
    commit(r, "d.txt", "hello Secretname\n")
    result, text = land(proj, r)
    check("landing gate: a denied word in an added line is not landed",
          (result["state"], result["reason"], "d.txt adds 'Secretname'" in text,
           git(proj.root, "rev-parse", "main"), origin_main(origin)),
          ("not_landed", "gate", True, here, pushed))
    brief = wt.continuation_brief(proj, r["job"], result)
    check("landing gate: the continuation says to rewrite the branch",
          ("push gate" in brief and "d.txt adds 'Secretname'" in brief
           and "placeholder" in brief), True)
    # ...and fixed in a later commit on the branch is still refused: the
    # history keeps it.
    commit(r, "d.txt", "hello\n")
    result, _ = land(proj, r)
    check("landing gate: removing it in a later commit is still refused",
          (result["state"], result["reason"]), ("not_landed", "gate"))
    # The job rewrites its own commit: lands and is pushed.
    git(Path(r["path"]), "reset", "-q", "--soft", "main")
    git(Path(r["path"]), "commit", "-qm", "add d.txt")
    result, _ = land(proj, r)
    check("landing gate: the branch rewritten without it lands and is pushed",
          (result["state"], result["pushed"]), ("landed", True))
    # A commit already on main (put there before the landing asked) is the
    # push's to hold, not a later job's: that job lands, its push is held.
    pushed = origin_main(origin)
    (proj.root / "f.txt").write_text("hello Secretname\n")
    git(proj.root, "add", "-A")
    git(proj.root, "commit", "-qm", "on main before the landing gate")
    r = start(proj, "20261116-100000-00000005")
    commit(r, "g.txt", "g\n")
    result, text = land(proj, r)
    check("gate: an older held commit holds the push, not the next landing",
          (result["state"], isinstance(result["pushed"], str),
           "f.txt adds 'Secretname'" in text, origin_main(origin)),
          ("landed", True, True, pushed))
    git(proj.root, "reset", "-q", "--hard", pushed)   # the person's fix: drop it

    # A brief's title that names a denied word: the merge says only the branch.
    r = start(proj, "20261116-100000-00000009")
    commit(r, "h.txt", "h\n")
    (proj.root / "i.txt").write_text("i\n")          # main moves: a real merge
    git(proj.root, "add", "-A")
    git(proj.root, "commit", "-qm", "main moves")
    git(proj.root, "push", "-q", "origin", "main")
    result = wt.land(proj, r, f"Land {r['branch']}: the Secretname page")
    check("landing gate: a denied title is left out of the merge message",
          (result["state"], result["pushed"],
           git(proj.root, "log", "-1", "--format=%s", "main")),
          ("landed", True, f"Land {r['branch']}"))

    # An allowed file, a path, a message.
    r = start(proj, "20261116-100000-00000006")
    commit(r, "docs/ok.md", "Secretname is allowed here\n")
    result, _ = land(proj, r)
    check("gate: an `allow` line lets that file's match through",
          result["pushed"], True)
    r = start(proj, "20261116-100000-00000007")
    commit(r, "box-only-host/x.txt", "x\n")
    result, text = land(proj, r)
    check("landing gate: a denied path is not landed",
          (result["reason"], "path box-only-host/x.txt" in text), ("gate", True))
    r = start(proj, "20261116-100000-00000008")
    commit(r, "e.txt", "e\n", msg="mention Secretname in the message")
    result, text = land(proj, r)
    # A denied commit message can be replaced while preserving the work.
    check("landing gate: a denied word in a message never reaches main or origin",
          (result["state"], "its message names 'Secretname'" in text,
           "Secretname" in git(proj.root, "log", "--format=%B", "main")),
          ("landed", True, False))
    git(proj.root, "config", "loam.pushDeny", str(root / "gone"))
    check("gate: a deny list that is missing holds everything",
          any("is missing" in p for p in wt.push_gate(proj.root, None)), True)
    git(proj.root, "config", "loam.pushDeny", str(deny))

    # -- main rewritten under a running job.
    proj, origin = make("rewritten")
    pre = start(proj, "20261116-100000-0000000a")
    commit(pre, "old.txt", "private note\n")
    result, _ = land(proj, pre)
    git(origin, "update-ref", "refs/heads/main", git(proj.root, "rev-parse", "main~1"))
    git(proj.root, "fetch", "-q", "origin")   # origin never had the old commit
    late = start(proj, "20261116-100000-0000000b")       # begins on the old history
    commit(late, "mine.txt", "the job's own work\n")
    # The rewrite: main without the old commit, as a different commit.
    root_commit = git(proj.root, "rev-list", "--max-parents=0", "main")
    git(proj.root, "checkout", "-q", "-B", "main", root_commit)
    (proj.root / "clean.txt").write_text("rewritten\n")
    git(proj.root, "add", "-A")
    git(proj.root, "commit", "-qm", "the rewrite")
    rewritten = git(proj.root, "rev-parse", "main")
    result, text = land(proj, late)
    files = git(proj.root, "ls-tree", "--name-only", "main").split()
    check("rewritten: the job lands on the new main",
          (result["state"], git(proj.root, "merge-base", "--is-ancestor", rewritten,
                                "main") == ""), ("landed", True))
    check("rewritten: its own file came, the old history did not",
          ("mine.txt" in files, "old.txt" in files, "clean.txt" in files),
          (True, False, True))
    check("rewritten: the replayed commit is the checkout's identity",
          git(proj.root, "show", "-s", "--format=%s|%an <%ae>|%cn <%ce>", "main"),
          f"add mine.txt|{NAME} <{EMAIL}>|{NAME} <{EMAIL}>")
    check("rewritten: the landing said why, and origin took the new main",
          (result.get("reason"), result["pushed"], origin_main(origin)),
          (None, True, git(proj.root, "rev-parse", "main")))
    check("rewritten: main is one commit past the rewrite (a fast-forward)",
          git(proj.root, "rev-list", "--count", f"{rewritten}..main"), "1")

    # Reload the job record for each landing, as separate launcher processes do.
    def land_from_disk(project, record, keep_tree=False):
        fresh = wt.read_record(project.jobs / record["job"])
        return wt.land(project, fresh, f"Land {record['branch']}",
                       keep_tree=keep_tree)

    def rewrite_main(project, since: str, old: str, new: str) -> None:
        """A filter-branch over `since..main` rewording one message, as a
        scrub before a push does; origin is put at the result."""
        subprocess.run(["git", "-C", str(project.root), "filter-branch", "-f",
                        "--msg-filter", f"sed 's/{old}/{new}/'",
                        f"{since}..main"], check=True, capture_output=True,
                       env=dict(os.environ, FILTER_BRANCH_SQUELCH_WARNING="1"))
        git(project.root, "update-ref", "-d", "refs/original/refs/heads/main")
        git(project.root, "push", "-q", "-f", "origin", "main")

    def in_main(project, sha: str) -> bool:
        return subprocess.run(["git", "-C", str(project.root), "merge-base",
                               "--is-ancestor", sha, "main"]).returncode == 0

    # (a) The branch took a commit from main by a mid-job landing; main was
    # rewritten after the job's base; the final landing merges.
    proj, origin = make("predates")
    git(proj.root, "config", "loam.pushGate", "true")
    base = git(proj.root, "rev-parse", "main")
    job = start(proj, "20261116-100000-0000000c")
    other = start(proj, "20261116-100000-0000000d")
    commit(other, "x.txt", "x\n", msg="unscrubbed x")
    land(proj, other)
    old_x = git(proj.root, "rev-parse", "main")
    commit(job, "j1.txt", "one\n")
    first = land_from_disk(proj, job, keep_tree=True)
    rewrite_main(proj, base, "unscrubbed", "scrubbed")
    commit(job, "j2.txt", "two\n")
    result = land_from_disk(proj, job)
    files = git(proj.root, "ls-tree", "--name-only", "main").split()
    check("predates (a): the mid-job landing landed",
          first["state"], "landed")
    check("predates (a): the final landing lands and pushes",
          (result["state"], result["pushed"],
           origin_main(origin) == git(proj.root, "rev-parse", "main")),
          ("landed", True, True))
    check("predates (a): the rewritten commit does not come back",
          (in_main(proj, old_x),
           git(proj.root, "log", "--format=%s", "main").count("unscrubbed x"),
           git(proj.root, "log", "--format=%s", "main").count("scrubbed x")),
          (False, 0, 1))
    check("predates (a): the job's own work is all there",
          ("j1.txt" in files, "j2.txt" in files, "x.txt" in files), (True, True, True))

    # (b) The exact sequence: the base itself is rewritten, a mid-job landing
    # replays the branch (and the record keeps the old base), the job lands
    # mid-job again, main is rewritten a second time, the job lands.
    proj, origin = make("twice")
    git(proj.root, "config", "loam.pushGate", "true")
    (proj.root / "b.txt").write_text("b\n")
    git(proj.root, "add", "-A")
    git(proj.root, "commit", "-qm", "base one")
    git(proj.root, "push", "-q", "origin", "main")
    root_commit = git(proj.root, "rev-list", "--max-parents=0", "main")
    job = start(proj, "20261116-100000-0000000e")
    commit(job, "k1.txt", "one\n")
    rewrite_main(proj, root_commit, "base one", "base 1")        # rewrite 1
    first = land_from_disk(proj, job, keep_tree=True)
    commit(job, "k2.txt", "two\n", msg="unscrubbed k2")
    second = land_from_disk(proj, job, keep_tree=True)
    old_k2 = git(proj.root, "rev-parse", "main")
    rewrite_main(proj, root_commit, "unscrubbed", "scrubbed")     # rewrite 2
    commit(job, "k3.txt", "three\n")
    result = land_from_disk(proj, job)
    subjects = git(proj.root, "log", "--format=%s", "main").splitlines()
    check("predates (b): the record still names the first base",
          (wt.read_record(proj.jobs / job["job"])["base"] == job["base"],
           in_main(proj, job["base"])), (True, False))
    check("predates (b): both mid-job landings landed",
          (first["state"], second["state"]), ("landed", "landed"))
    check("predates (b): the final landing lands and pushes",
          (result["state"], result["pushed"]), ("landed", True))
    check("predates (b): nothing from before either rewrite comes back",
          (in_main(proj, old_k2), "unscrubbed k2" in subjects, "base one" in subjects),
          (False, False, False))
    check("predates (b): main is the rewritten main plus the job's last commit",
          subjects, ["add k3.txt", "scrubbed k2", "add k1.txt", "base 1", "start"])

    def subjects_of(project) -> list[str]:
        return git(project.root, "log", "--format=%s", "main").splitlines()

    def plan_now(project, record):
        """The dry check: what the landing's replay will do, read before it."""
        tree = Path(record["path"])
        git(tree, "fetch", "-q", "origin", "+main:main")
        if not hasattr(wt, "replay_plan"):
            return "no dry check"     # older checkout without replay_plan
        fresh = wt.read_record(project.jobs / record["job"])
        plan = wt.replay_plan(project.root, tree, fresh, git(tree, "rev-parse", "main"),
                              git(tree, "rev-parse", record["branch"]))
        return {k: [git(tree, "log", "-1", "--format=%s", c) for c in plan[k]]
                for k in ("commits", "skipped")} if plan else None

    # A missing reflog leaves the recorded base as the fallback for replay.
    proj, origin = make("stuck")
    git(proj.root, "config", "loam.pushGate", "true")
    (proj.root / "b.txt").write_text("b\n")
    git(proj.root, "add", "-A")
    git(proj.root, "commit", "-qm", "unscrubbed base")
    git(proj.root, "push", "-q", "origin", "main")
    root_commit = git(proj.root, "rev-list", "--max-parents=0", "main")
    job = start(proj, "20261116-100000-0000000f")
    commit(job, "m1.txt", "one\n", msg="unscrubbed m1")
    first = land_from_disk(proj, job, keep_tree=True)
    rewrite_main(proj, root_commit, "unscrubbed", "scrubbed")   # the base too
    git(proj.root, "reflog", "expire", "--expire=now", "--all")
    commit(job, "m2.txt", "two\n")
    plan = plan_now(proj, job)
    result = land_from_disk(proj, job)
    check("stuck (c): the mid-job landing landed", first["state"], "landed")
    check("stuck (c): the dry check names what the replay skips",
          plan, {"commits": ["add m2.txt"], "skipped": ["unscrubbed m1"]})
    check("stuck (c): the final landing lands and pushes",
          (result["state"], result.get("reason"), result["pushed"]),
          ("landed", None, True))
    check("stuck (c): main is the rewritten main plus the job's new commit",
          subjects_of(proj), ["add m2.txt", "scrubbed m1", "scrubbed base", "start"])

    # (d) The reflog kept, and main already has one of the job's later
    # changes by another route (another job landed the same patch) before
    # the rewrite: the replay skips it and lands the rest.
    proj, origin = make("same-patch")
    git(proj.root, "config", "loam.pushGate", "true")
    job = start(proj, "20261116-100000-00000010")
    commit(job, "n1.txt", "one\n", msg="unscrubbed n1")
    land_from_disk(proj, job, keep_tree=True)
    commit(job, "fix.txt", "the same fix\n", msg="the fix, by this job")
    commit(job, "n3.txt", "three\n")
    other = start(proj, "20261116-100000-00000011")
    commit(other, "fix.txt", "the same fix\n", msg="the fix, by another job")
    land(proj, other)
    rewrite_main(proj, job["base"], "unscrubbed", "scrubbed")
    rewritten = git(proj.root, "rev-parse", "main")
    plan = plan_now(proj, job)
    result = land_from_disk(proj, job)
    check("same patch (d): the dry check skips the change main has",
          plan, {"commits": ["add n3.txt"], "skipped": ["the fix, by this job"]})
    check("same patch (d): the final landing lands and pushes",
          (result["state"], result.get("reason"), result["pushed"]),
          ("landed", None, True))
    check("same patch (d): main is the rewritten main plus the job's own",
          subjects_of(proj),
          ["add n3.txt", "the fix, by another job", "scrubbed n1", "start"])
    check("same patch (d): main's own commits are untouched (a fast-forward)",
          (in_main(proj, rewritten), origin_main(origin) == git(proj.root, "rev-parse", "main")),
          (True, True))
    # Invalid UTF-8 in a forced text diff must not break scanning.
    bin_repo = root / "binary"
    git(root, "init", "-q", "-b", "main", str(bin_repo))
    (bin_repo / "font.woff2").write_bytes(b"wOF2\x00\x01\x98\xff\xfe" * 300)
    git(bin_repo, "add", "-A")
    git(bin_repo, "commit", "-qm", "a font", who="Demo")
    sha = git(bin_repo, "rev-parse", "HEAD")
    shown = wt.git(bin_repo, "show", "--format=", "-U0", "--text", sha, check=False)
    check("a binary file's diff is read, not a crash",
          (shown.returncode, "\ufffd" in shown.stdout), (0, True))
    # -- Signed-off-by trailers when the resolved identity matches the deny list.
    so_name, so_email = "Secretname Person", "42+secretlogin@users.noreply.github.com"
    so_want = f"{so_name} <{so_email}>"
    so_deny = root / "signoff-deny"
    so_deny.write_text("# guarded\n\\bSecretname\\b\n\\bPerson\\b\n\\bsecretlogin\\b\nbox-only-host\n")
    proj, origin = make("signoff")
    git(proj.root, "config", "user.name", so_name)
    git(proj.root, "config", "user.email", so_email)
    git(proj.root, "config", "loam.pushGate", "true")
    git(proj.root, "config", "loam.pushDeny", str(so_deny))

    def signed_commit(record: dict, path: str, text: str, msg: str,
                      *, signoff: bool = False) -> str:
        tree = Path(record["path"])
        (tree / path).parent.mkdir(parents=True, exist_ok=True)
        (tree / path).write_text(text)
        git(tree, "add", "-A")
        flags = ["-s", "-qm", msg] if signoff else ["-qm", msg]
        git(tree, "commit", *flags)
        return git(tree, "rev-parse", "HEAD")

    # 1. Own Signed-off-by trailer via `git commit -s` passes and lands unsquashed.
    r = start(proj, "20261206-100000-00000020")
    signed_commit(r, "signed.txt", "clean content\n", "add signed file", signoff=True)
    result, _ = land(proj, r)
    landed_msg = git(proj.root, "log", "-1", "--format=%B", "main")
    check("sign-off: own Signed-off-by trailer lands unsquashed and pushes",
          (result["state"], result["pushed"], "squashed" in result,
           f"Signed-off-by: {so_want}" in landed_msg,
           origin_main(origin) == git(proj.root, "rev-parse", "main")),
          ("landed", True, False, True, True))

    # 2. Memory-only branch with own Signed-off-by lands directly (never dropped).
    r = start(proj, "20261206-100000-00000021")
    signed_commit(r, "memory/MEMORY.md", "- synthetic lesson\n", "record lesson", signoff=True)
    result, _ = land(proj, r)
    check("sign-off: memory-only branch with own sign-off lands and pushes",
          (result["state"], result["pushed"], result.get("notes_only"),
           "memory_held" in result,
           (proj.root / "memory" / "MEMORY.md").read_text()),
          ("landed", True, True, False, "- synthetic lesson\n"))

    # 3. Own Signed-off-by beside an outside contributor's Signed-off-by passes.
    r = start(proj, "20261206-100000-00000022")
    carry_msg = (
        "Carry contributor fix\n\n"
        "(cherry picked from commit 0123456789abcdef)\n"
        "Signed-off-by: Ada Lovelace <ada@example.org>\n"
        f"Signed-off-by: {so_want}\n"
    )
    signed_commit(r, "carried.txt", "contrib\n", carry_msg)
    result, _ = land(proj, r)
    check("sign-off: contributor sign-off plus own sign-off passes and lands",
          (result["state"], result["pushed"], "squashed" in result),
          ("landed", True, False))

    # 3b. Own Signed-off-by + Contributor-agreement: CLA-1.0 trailer passes and lands unsquashed.
    r = start(proj, "20261206-100000-00000026")
    cla_msg = (
        "Add change with CLA trailer\n\n"
        f"Signed-off-by: {so_want}\n"
        f"Contributor-agreement: CLA-1.0 {so_want}\n"
    )
    signed_commit(r, "cla.txt", "clean cla content\n", cla_msg)
    result, _ = land(proj, r)
    landed_cla_msg = git(proj.root, "log", "-1", "--format=%B", "main")
    check("sign-off: own Contributor-agreement CLA trailer lands unsquashed and pushes",
          (result["state"], result["pushed"], "squashed" in result,
           f"Contributor-agreement: CLA-1.0 {so_want}" in landed_cla_msg),
          ("landed", True, False, True))

    # 4. Guarded word elsewhere in message is still held, even with own sign-off.
    r = start(proj, "20261206-100000-00000023")
    sha = signed_commit(r, "s1.txt", "x\n", "Fix Secretname bug", signoff=True)
    held = wt.push_gate(proj.root, "main", head=sha, objects=Path(r["path"]),
                        expected=(so_name, so_email))
    check("sign-off: guarded word in subject is still held alongside own sign-off",
          held, [f"{sha[:7]}: its message names 'Secretname'"])

    sha = signed_commit(
        r, "s2.txt", "x\n",
        f"Fix bug\n\nPer Secretname's note.\n\nSigned-off-by: {so_want}\n",
    )
    held = wt.push_gate(proj.root, f"{sha}~1", head=sha, objects=Path(r["path"]),
                        expected=(so_name, so_email))
    check("sign-off: guarded word in body prose is still held alongside own sign-off",
          held, [f"{sha[:7]}: its message names 'Secretname'"])

    # 5. Any sign-off that is not the resolved identity's exact trailer is still held.
    bad_msgs = [
        ("wrong email in sign-off",
         f"Fix bug\n\nSigned-off-by: {so_name} <private@example.invalid>\n"),
        ("different person with guarded name",
         "Fix bug\n\nSigned-off-by: Other Secretname <other@example.org>\n"),
        ("different trailer key (Co-authored-by)",
         f"Fix bug\n\nCo-authored-by: {so_want}\n"),
        ("extra text on sign-off line",
         f"Fix bug\n\nSigned-off-by: {so_want} (extra)\n"),
        ("indented sign-off line",
         f"Fix bug\n\n  Signed-off-by: {so_want}\n"),
        ("sign-off used as subject line",
         f"Signed-off-by: {so_want}\n\nBody text.\n"),
        ("sign-off in middle of body (not trailing block)",
         f"Fix bug\n\nSigned-off-by: {so_want}\n\nMore prose below.\n"),
        ("wrong email in Contributor-agreement",
         f"Fix bug\n\nContributor-agreement: CLA-1.0 {so_name} <private@example.invalid>\n"),
        ("extra text on Contributor-agreement line",
         f"Fix bug\n\nContributor-agreement: CLA-1.0 {so_want} (extra)\n"),
        ("Contributor-agreement in middle of body",
         f"Fix bug\n\nContributor-agreement: CLA-1.0 {so_want}\n\nMore prose below.\n"),
    ]
    for idx, (label, msg) in enumerate(bad_msgs):
        sha = signed_commit(r, f"bad-{idx}.txt", "x\n", msg)
        held = wt.push_gate(proj.root, f"{sha}~1", head=sha, objects=Path(r["path"]),
                            expected=(so_name, so_email))
        check(f"sign-off: still held ({label})",
              any("its message names 'Secretname'" in h for h in held), True)
    check("sign-off: single-paragraph sign-off is never stripped",
          wt._strip_own_signoff(f"Signed-off-by: {so_want}\n", so_want),
          f"Signed-off-by: {so_want}\n")

    # 6. Guarded added line or path is still held even with own sign-off.
    r_line = start(proj, "20261206-100000-00000024")
    signed_commit(r_line, "leak.txt", "hello Secretname\n", "clean msg", signoff=True)
    result, _ = land(proj, r_line)
    check("sign-off: guarded added line is still held even with own sign-off",
          (result["state"], result["reason"]), ("not_landed", "gate"))

    r_path = start(proj, "20261206-100000-00000025")
    signed_commit(r_path, "box-only-host/x.txt", "x\n", "clean msg", signoff=True)
    result, _ = land(proj, r_path)
    check("sign-off: guarded path is still held even with own sign-off",
          (result["state"], result["reason"]), ("not_landed", "gate"))

    # -- Verified public contributor Co-authored-by / DCO / CLA trailers.
    c1_name, c1_email = "Contrib Alpha", "1001+contribalpha@users.noreply.github.com"
    c1_who = f"{c1_name} <{c1_email}>"
    c2_name, c2_personal, c2_email = (
        "Contrib Beta",
        "beta@personal.example.org",
        "2002+contribbeta@users.noreply.github.com",
    )
    c2_who = f"{c2_name} <{c2_email}>"
    c3_name, c3_email = "DcoOnly Gamma", "3003+dcoonly@users.noreply.github.com"
    c3_who = f"{c3_name} <{c3_email}>"
    guard_name, guard_email = "Guarded Relative", "9999+guardedrel@users.noreply.github.com"
    guard_who = f"{guard_name} <{guard_email}>"

    co_deny = root / "coauthor-deny"
    co_deny.write_text(
        "# guarded names including published contributors and private people\n"
        "\\bSecretname\\b\n"
        "\\bPerson\\b\n"
        "\\bsecretlogin\\b\n"
        "\\bContrib\\b\n"
        "\\bAlpha\\b\n"
        "\\bcontribalpha\\b\n"
        "\\bBeta\\b\n"
        "\\bcontribbeta\\b\n"
        "\\bDcoOnly\\b\n"
        "\\bdcoonly\\b\n"
        "\\bGuarded\\b\n"
        "\\bRelative\\b\n"
        "\\bguardedrel\\b\n"
        "203\\.0\\.113\\.42\n"
        "box-only-host\n"
    )
    co_proj, co_origin = make("coauthor")
    git(co_proj.root, "config", "user.name", so_name)
    git(co_proj.root, "config", "user.email", so_email)
    git(co_proj.root, "config", "loam.pushGate", "true")
    git(co_proj.root, "config", "loam.pushDeny", str(co_deny))

    def publish_commit(repo_path: Path, fname: str, text: str, msg: str,
                       aname: str, aemail: str, *, push_it: bool = True) -> str:
        (repo_path / fname).write_text(text)
        git(repo_path, "add", "-A")
        subprocess.run(
            ["git", "-C", str(repo_path),
             "-c", f"user.name={aname}", "-c", f"user.email={aemail}",
             "commit", "-qm", msg],
            check=True, capture_output=True, text=True,
        )
        if push_it:
            git(repo_path, "push", "-q", "origin", "main")
            git(repo_path, "fetch", "-q", "origin")
        return git(repo_path, "rev-parse", "main")

    # Seed origin/main with:
    # - a maintainer commit (so_name <so_email>)
    # - Contrib Alpha published directly as noreply commit author
    # - Contrib Beta published with personal author email + matching DCO & CLA noreply trailers
    # - DcoOnly Gamma appearing ONLY in Signed-off-by (no CLA, different non-noreply author) -> NOT verified
    publish_commit(co_proj.root, "m0.txt", "maintainer\n", "maintainer setup", so_name, so_email)
    publish_commit(co_proj.root, "c1.txt", "alpha\n", "PR #1", c1_name, c1_email)
    publish_commit(
        co_proj.root, "c2.txt", "beta\n",
        f"PR #2\n\nSigned-off-by: {c2_who}\nContributor-agreement: CLA-1.0 {c2_who}\n",
        c2_name, c2_personal,
    )
    publish_commit(
        co_proj.root, "c3.txt", "gamma\n",
        f"PR #3\n\nSigned-off-by: {c3_who}\n",
        "Plain Author", "plain@example.org",
    )

    def scrub_check_at(repo_path: Path | str, rev_spec: str, deny_path: Path,
                       *, published_ref: str | None = None) -> dict:
        cmd = [sys.executable, str(ROOT / "bin" / "scrub-check"),
               str(repo_path), "--deny", str(deny_path),
               "--at", rev_spec, "--show", "--json"]
        if published_ref:
            cmd += ["--published-ref", published_ref]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        return json.loads(res.stdout)

    def commit_raw(record: dict, path: str, text: str, msg: str) -> str:
        tree = Path(record["path"])
        (tree / path).parent.mkdir(parents=True, exist_ok=True)
        (tree / path).write_text(text)
        git(tree, "add", "-A")
        subprocess.run(
            ["git", "-C", str(tree), "commit", "--cleanup=verbatim", "-q", "-F", "-"],
            input=msg.encode("utf-8"), check=True, capture_output=True,
        )
        return git(tree, "rev-parse", "HEAD")

    # 1. Genuine job commit with verified contributor Co-authored-by (author-proven) lands and pushes intact.
    r = start(co_proj, "20261216-100000-00000030")
    commit_raw(
        r, "rebuilt1.txt", "clean rebuild\n",
        f"Rebuild input cleanly\n\nPlain body explaining the fix.\n\nCo-authored-by: {c1_who}\n",
    )
    result, _ = land(co_proj, r)
    landed_sha = git(co_proj.root, "rev-parse", "main")
    landed_msg = git(co_proj.root, "log", "-1", "--format=%B", "main")
    sc = scrub_check_at(co_proj.root, landed_sha, co_deny)
    check("co-author: verified noreply-author contributor lands unsquashed and pushes intact",
          (result["state"], result["pushed"], "squashed" in result,
           f"Co-authored-by: {c1_who}" in landed_msg,
           origin_main(co_origin) == landed_sha, sc["hits"]),
          ("landed", True, False, True, True, 0))

    # 2. Genuine job commit with verified contributor Co-authored-by (DCO+CLA-proven) and Co-Authored-By casing.
    r = start(co_proj, "20261216-100000-00000031")
    commit_raw(
        r, "rebuilt2.txt", "clean rebuild 2\n",
        f"Rebuild second fix\n\nCo-Authored-By: {c2_who}\nSigned-off-by: {so_want}\n"
        f"Contributor-agreement: CLA-1.0 {so_want}\n",
    )
    result, _ = land(co_proj, r)
    landed_sha2 = git(co_proj.root, "rev-parse", "main")
    landed_msg2 = git(co_proj.root, "log", "-1", "--format=%B", "main")
    sc2 = scrub_check_at(co_proj.root, landed_sha2, co_deny)
    check("co-author: DCO+CLA-proven contributor + own trailers land intact and scrub-check clean",
          (result["state"], result["pushed"], "squashed" in result,
           f"Co-Authored-By: {c2_who}" in landed_msg2, sc2["hits"]),
          ("landed", True, False, True, 0))

    # 3. Verified contributor DCO + CLA trailers on a carried commit pass push_gate and scrub-check.
    r = start(co_proj, "20261216-100000-00000032")
    sha_dco = commit_raw(
        r, "carried-contrib.txt", "clean\n",
        f"Carry fix\n\nSigned-off-by: {c1_who}\nContributor-agreement: CLA-1.0 {c1_who}\n",
    )
    held_dco = wt.push_gate(co_proj.root, "main", head=sha_dco, objects=Path(r["path"]),
                            expected=(so_name, so_email))
    sc_dco_no_ref = scrub_check_at(Path(r["path"]), sha_dco, co_deny)
    sc_dco = scrub_check_at(Path(r["path"]), sha_dco, co_deny,
                            published_ref=origin_main(co_origin))
    check("co-author: verified contributor DCO+CLA trailers pass push_gate and scrub-check",
          (held_dco, sc_dco_no_ref["hits"] > 0, sc_dco["hits"]), ([], True, 0))

    # 4. Adversarial smuggling cases — every one must be refused by BOTH push_gate and scrub-check.
    r_bad = start(co_proj, "20261216-100000-00000033")
    cyrillic_o_who = c1_who.replace("o", "\u043e", 1)
    adversarial = [
        ("fake Co-authored-by with guarded non-contributor",
         f"Fix bug\n\nCo-authored-by: {guard_who}\n"),
        ("contributor personal (non-noreply) email",
         f"Fix bug\n\nCo-authored-by: {c2_name} <{c2_personal}>\n"),
        ("DCO-only identity without CLA or noreply authorship",
         f"Fix bug\n\nCo-authored-by: {c3_who}\n"),
        ("guarded name paired with verified contributor email",
         f"Fix bug\n\nCo-authored-by: {guard_name} <{c1_email}>\n"),
        ("verified contributor name paired with guarded email",
         f"Fix bug\n\nCo-authored-by: {c1_name} <{guard_email}>\n"),
        ("guarded name smuggled in email local part",
         f"Fix bug\n\nCo-authored-by: {c1_name} <1001+guardedrel@users.noreply.github.com>\n"),
        ("missing numeric user id when origin/main has id+login",
         f"Fix bug\n\nCo-authored-by: {c1_name} <contribalpha@users.noreply.github.com>\n"),
        ("spoofed noreply subdomain",
         f"Fix bug\n\nCo-authored-by: {c1_name} <1001+contribalpha@evil.users.noreply.github.com>\n"),
        ("extra angle-bracketed email on trailer line",
         f"Fix bug\n\nCo-authored-by: {c1_who} <{guard_email}>\n"),
        ("own identity in Co-authored-by",
         f"Fix bug\n\nCo-authored-by: {so_want}\n"),
        ("genuine contributor alongside fake guarded Co-authored-by",
         f"Fix bug\n\nCo-authored-by: {c1_who}\nCo-authored-by: {guard_who}\n"),
        ("non-allowed trailer key Acked-by with verified contributor",
         f"Fix bug\n\nAcked-by: {c1_who}\n"),
        ("contributor name in subject alongside valid Co-authored-by",
         f"Fix {c1_name} issue\n\nCo-authored-by: {c1_who}\n"),
        ("contributor name in body prose alongside valid Co-authored-by",
         f"Fix bug\n\nThanks to {c1_name} for the idea.\n\nCo-authored-by: {c1_who}\n"),
        ("trailer-looking line in middle of body",
         f"Fix bug\n\nCo-authored-by: {c1_who}\n\nMore prose below.\n"),
        ("trailer glued to prose without blank line",
         f"Fix bug\n\nSome prose.\nCo-authored-by: {c1_who}\n"),
        ("prose glued after trailer in final paragraph",
         f"Fix bug\n\nCo-authored-by: {c1_who}\nTrailing prose.\n"),
        ("trailer used as subject line",
         f"Co-authored-by: {c1_who}\n\nBody text.\n"),
        ("single-paragraph trailer only",
         f"Co-authored-by: {c1_who}\n"),
        ("indented Co-authored-by",
         f"Fix bug\n\n  Co-authored-by: {c1_who}\n"),
        ("double space after colon",
         f"Fix bug\n\nCo-authored-by:  {c1_who}\n"),
        ("trailing space on Co-authored-by",
         f"Fix bug\n\nCo-authored-by: {c1_who} \n"),
        ("extra text after Co-authored-by",
         f"Fix bug\n\nCo-authored-by: {c1_who} (rebuilt)\n"),
        ("multiline folded continuation with guarded name",
         f"Fix bug\n\nCo-authored-by: {c1_who}\n  {guard_name}\n"),
        ("multiline folded continuation poisons whole trailer block",
         f"Fix bug\n\nCo-authored-by: {c1_who}\n  harmless continuation\n"),
        ("CR embedded inside trailer line",
         f"Fix bug\n\nCo-authored-by: {c1_who}\r\n"),
        ("CR-only fake blank line separator",
         f"Fix bug\r\rCo-authored-by: {c1_who}\n"),
        ("U+2028 line separator fake blank line",
         f"Fix bug\u2028\u2028Co-authored-by: {c1_who}\n"),
        ("U+2029 paragraph separator in trailer",
         f"Fix bug\n\nCo-authored-by: {c1_who}\u2029extra\n"),
        ("zero-width space in trailer",
         f"Fix bug\n\nCo-authored-by: {c1_who}\u200b\n"),
        ("bidi override in trailer",
         f"Fix bug\n\nCo-authored-by: \u202e{c1_who}\n"),
        ("NBSP after colon",
         f"Fix bug\n\nCo-authored-by:\u00a0{c1_who}\n"),
        ("invisible-only fake subject line",
         f"\u200b\n\nCo-authored-by: {c1_who}\n"),
        ("space-only blank separator line",
         f"Fix bug\n \nCo-authored-by: {c1_who}\n"),
        ("Cyrillic homoglyph in contributor name",
         f"Fix bug\n\nCo-authored-by: {cyrillic_o_who}\n"),
        ("IPv4 / box-ip smuggled in CLA version for own identity",
         f"Fix bug\n\nContributor-agreement: CLA-203.0.113.42 {so_want}\n"),
        ("IPv4 / box-ip smuggled in CLA version for verified contributor",
         f"Fix bug\n\nContributor-agreement: CLA-203.0.113.42 {c1_who}\n"),
        ("overlong CLA version digits rejected",
         f"Fix bug\n\nContributor-agreement: CLA-12345.0 {c1_who}\n"),
        ("Arabic-Indic digits in CLA version rejected",
         f"Fix bug\n\nContributor-agreement: CLA-\u0661.\u0660 {c1_who}\n"),
    ]
    pub_sha = origin_main(co_origin)
    for idx, (label, msg) in enumerate(adversarial):
        sha = commit_raw(r_bad, f"adv-{idx}.txt", "clean\n", msg)
        held = wt.push_gate(co_proj.root, f"{sha}~1", head=sha, objects=Path(r_bad["path"]),
                            expected=(so_name, so_email))
        sc_adv = scrub_check_at(Path(r_bad["path"]), sha, co_deny, published_ref=pub_sha)
        check(f"adversarial refused ({label})",
              (bool(held), sc_adv["hits"] > 0), (True, True))

    # 5. Contributor name in file contents or file path is still refused (even with valid Co-authored-by).
    r_f = start(co_proj, "20261216-100000-00000034")
    sha_file = commit_raw(
        r_f, "src.txt", f"credit {c1_name}\n",
        f"Clean subject\n\nCo-authored-by: {c1_who}\n",
    )
    held_f = wt.push_gate(co_proj.root, "main", head=sha_file, objects=Path(r_f["path"]),
                          expected=(so_name, so_email))
    sc_f = scrub_check_at(Path(r_f["path"]), sha_file, co_deny)
    check("co-author: contributor name in file contents still refused by gate and scrub-check",
          (any("adds 'Contrib'" in h for h in held_f), sc_f["hits"] > 0), (True, True))

    r_p = start(co_proj, "20261216-100000-00000035")
    sha_path = commit_raw(
        r_p, f"{c1_name.replace(' ', '-')}/x.txt", "clean\n",
        f"Clean subject\n\nCo-authored-by: {c1_who}\n",
    )
    held_p = wt.push_gate(co_proj.root, "main", head=sha_path, objects=Path(r_p["path"]),
                          expected=(so_name, so_email))
    sc_p = scrub_check_at(Path(r_p["path"]), sha_path, co_deny)
    check("co-author: contributor name in file path still refused by gate and scrub-check",
          (any("path " in h for h in held_p), sc_p["hits"] > 0), (True, True))

    # 6. Self-bootstrap attacks:
    # (a) Unpushed local commit on canonical main cannot bootstrap a guarded non-contributor.
    saved_main = git(co_proj.root, "rev-parse", "main")
    publish_commit(co_proj.root, "unpushed.txt", "x\n", "unpushed bootstrap",
                   guard_name, guard_email, push_it=False)
    r_boot = start(co_proj, "20261216-100000-00000036")
    sha_boot = commit_raw(r_boot, "use-boot.txt", "x\n", f"Use unpushed\n\nCo-authored-by: {guard_who}\n")
    held_boot = wt.push_gate(co_proj.root, "main", head=sha_boot, objects=Path(r_boot["path"]),
                             expected=(so_name, so_email))
    check("adversarial: unpushed local commit on main cannot bootstrap contributor",
          any("its message names" in h for h in held_boot), True)
    git(co_proj.root, "reset", "-q", "--hard", saved_main)

    # (b) Earlier commit on the job branch cannot bootstrap a guarded non-contributor.
    r_boot2 = start(co_proj, "20261216-100000-00000037")
    t_b2 = Path(r_boot2["path"])
    (t_b2 / "b1.txt").write_text("x\n")
    git(t_b2, "add", "-A")
    subprocess.run(
        ["git", "-C", str(t_b2), "-c", f"user.name={guard_name}", "-c", f"user.email={guard_email}",
         "commit", "-qm", f"bootstrap\n\nSigned-off-by: {guard_who}\nContributor-agreement: CLA-1.0 {guard_who}"],
        check=True, capture_output=True, text=True,
    )
    sha_b2 = commit_raw(r_boot2, "b2.txt", "y\n", f"Use branch boot\n\nCo-authored-by: {guard_who}\n")
    held_b2 = wt.push_gate(co_proj.root, f"{sha_b2}~1", head=sha_b2, objects=t_b2,
                           expected=(so_name, so_email))
    sc_b2 = scrub_check_at(t_b2, sha_b2, co_deny)
    check("adversarial: earlier job-branch commit cannot bootstrap contributor",
          (any("its message names" in h for h in held_b2), sc_b2["hits"] > 0), (True, True))

    # (c) since=None (nothing on remote yet) authorizes zero contributors.
    r_none = start(co_proj, "20261216-100000-00000038")
    sha_none = commit_raw(r_none, "first.txt", "x\n", f"Initial\n\nCo-authored-by: {c1_who}\n")
    held_none = wt.push_gate(co_proj.root, None, head=sha_none, objects=Path(r_none["path"]),
                             expected=(so_name, so_email))
    check("adversarial: since=None authorizes zero published contributors",
          any(sha_none[:7] in h and "its message names" in h for h in held_none), True)

    # (d) Single-commit clean cut in bin/scrub-check has zero contributor exemptions.
    cut_repo = root / "single-cut"
    subprocess.run(["git", "init", "-q", "-b", "main", str(cut_repo)], check=True)
    (cut_repo / "readme.txt").write_text("clean\n")
    git(cut_repo, "add", "-A")
    subprocess.run(
        ["git", "-C", str(cut_repo), "-c", f"user.name={NAME}", "-c", f"user.email={EMAIL}",
         "commit", "-qm", f"Cut\n\nCo-authored-by: {c1_who}\n"],
        check=True, capture_output=True, text=True,
    )
    sc_cut = scrub_check_at(cut_repo, "main", co_deny)
    check("scrub-check: 1-commit clean cut still refuses guarded Co-authored-by",
          (sc_cut["ok"], sc_cut["hits"] > 0), (False, True))

    # (e) Defense-in-depth: strip_allowed_trailers rejects malformed/own entries passed directly.
    check("strip_allowed_trailers: ignores own and non-noreply entries in contributors set",
          pt.strip_allowed_trailers(
              f"Fix\n\nCo-authored-by: {so_want}\nCo-authored-by: {c2_name} <{c2_personal}>\n",
              own=so_want,
              contributors={so_want, f"{c2_name} <{c2_personal}>"},
          ),
          f"Fix\n\nCo-authored-by: {so_want}\nCo-authored-by: {c2_name} <{c2_personal}>\n")
    check("strip_allowed_trailers: rejects untrimmed/malformed own identity",
          pt.strip_allowed_trailers(f"Fix\n\nSigned-off-by:  {so_want}\n", own=f" {so_want}"),
          f"Fix\n\nSigned-off-by:  {so_want}\n")
    check("published_contributors: rejects flag/range/negation refs",
          (pt.published_contributors(co_proj.root, "--all"),
           pt.published_contributors(co_proj.root, "HEAD~1..HEAD"),
           pt.published_contributors(co_proj.root, "^main")),
          (frozenset(), frozenset(), frozenset()))

    # (f) Gated repo with NO refs/remotes/origin/main: unpushed local main cannot bootstrap contributors.
    no_origin_repo = root / "no-origin"
    subprocess.run(["git", "init", "-q", "-b", "main", str(no_origin_repo)], check=True)
    git(no_origin_repo, "config", "user.name", so_name)
    git(no_origin_repo, "config", "user.email", so_email)
    git(no_origin_repo, "config", "loam.pushGate", "true")
    git(no_origin_repo, "config", "loam.pushDeny", str(co_deny))
    (no_origin_repo / "init.txt").write_text("init\n")
    git(no_origin_repo, "add", "-A")
    subprocess.run(
        ["git", "-C", str(no_origin_repo), "-c", f"user.name={guard_name}",
         "-c", f"user.email={guard_email}", "commit", "-qm", "local unpushed"],
        check=True, capture_output=True, text=True,
    )
    base_no_origin = git(no_origin_repo, "rev-parse", "main")
    (no_origin_repo / "next.txt").write_text("next\n")
    git(no_origin_repo, "add", "-A")
    subprocess.run(
        ["git", "-C", str(no_origin_repo), "commit", "-qm",
         f"Try bootstrap\n\nCo-authored-by: {guard_who}\n"],
        check=True, capture_output=True, text=True,
    )
    held_no_origin = wt.push_gate(no_origin_repo, base_no_origin, head="main",
                                  expected=(so_name, so_email))
    sc_local_no_origin = scrub_check_at(no_origin_repo, "main", co_deny)
    sc_file_url = scrub_check_at(f"file://{no_origin_repo}", "main", co_deny)
    check("adversarial: missing origin/main and file:// mirror both refuse unpushed bootstrap",
          (bool(held_no_origin), sc_local_no_origin["hits"] > 0, sc_file_url["hits"] > 0),
          (True, True, True))

    # (g) bin/scrub-check with author != committer refuses Co-authored-by: <committer>.
    r_mix = start(co_proj, "20261216-100000-00000039")
    t_mix = Path(r_mix["path"])
    (t_mix / "mix.txt").write_text("clean\n")
    git(t_mix, "add", "-A")
    env_mix = dict(
        os.environ,
        GIT_AUTHOR_NAME="Neutral Author",
        GIT_AUTHOR_EMAIL="neutral@example.org",
        GIT_COMMITTER_NAME=so_name,
        GIT_COMMITTER_EMAIL=so_email,
    )
    subprocess.run(
        ["git", "-C", str(t_mix), "commit", "-qm", f"Mixed\n\nCo-authored-by: {so_want}\n"],
        env=env_mix, check=True, capture_output=True, text=True,
    )
    sha_mix = git(t_mix, "rev-parse", "HEAD")
    sc_mix = scrub_check_at(t_mix, sha_mix, co_deny, published_ref=pub_sha)
    check("adversarial: scrub-check refuses Co-authored-by: <committer> when author != committer",
          sc_mix["hits"] > 0, True)

    # (h) Re-auditing a commit already on origin/main in push_gate does not self-bootstrap.
    re_proj, _re_origin = make("reaudit")
    git(re_proj.root, "config", "user.name", so_name)
    git(re_proj.root, "config", "user.email", so_email)
    git(re_proj.root, "config", "loam.pushGate", "true")
    git(re_proj.root, "config", "loam.pushDeny", str(co_deny))
    sha_self = publish_commit(
        re_proj.root, "self.txt", "x\n",
        f"Self bootstrap\n\nSigned-off-by: {guard_who}\n"
        f"Contributor-agreement: CLA-1.0 {guard_who}\n"
        f"Co-authored-by: {guard_who}\n",
        so_name, so_email, push_it=True,
    )
    parent_self = git(re_proj.root, "rev-parse", f"{sha_self}~1")
    held_self = wt.push_gate(re_proj.root, f"{sha_self}~1", head=sha_self,
                             expected=(so_name, so_email))
    check("adversarial: re-auditing commit on origin/main cannot self-bootstrap",
          (wt._published_ref(re_proj.root, f"{sha_self}~1", head=sha_self) == parent_self,
           any("its message names" in h for h in held_self)),
          (True, True))

finally:
    wt.WORKTREES, loam_lock.LOCK_DIR = saved
    shutil.rmtree(root, ignore_errors=True)

print(f"\n{'all passed' if not fails else f'{fails} failed'}")
sys.exit(1 if fails else 0)
