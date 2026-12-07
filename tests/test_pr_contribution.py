#!/usr/bin/env python3
"""End-to-end sealed tests for upstream pull requests (`loam report pr`):
preparation isolation, strict commit scrubbing, unsigned staging & sign-off
at Send using loam_git_identity, moved-branch refusal, fork/push/open (both
direct 201 and cross-repo 403 -> compare URL + unauthenticated discovery),
Updates #N fast-forward flow, nightly PR follow-up (comment, changes requested,
review comment, merged, closed), no-GitHub fallback, broker card route, and
`loam update` dissolving merged rebased/squashed contributions.

Run: python3 tests/test_pr_contribution.py
"""

from __future__ import annotations

import asyncio
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

AGENTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AGENTS / "lib"))

fails = 0


def check(label: str, cond: bool, detail: str = "") -> None:
    global fails  # noqa: PLW0603
    fails += not cond
    print(f"{'PASS' if cond else 'FAIL'}  {label}" + ("" if cond else f"  | {detail}"))


def git(repo: Path, *args: str, who: tuple[str, str] = ("Dev", "dev@example.test"),
        date: str | None = None, check_rc: bool = True) -> subprocess.CompletedProcess:
    env = {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",
        "LC_ALL": "C",
        "GIT_AUTHOR_NAME": who[0],
        "GIT_AUTHOR_EMAIL": who[1],
        "GIT_COMMITTER_NAME": who[0],
        "GIT_COMMITTER_EMAIL": who[1],
    }
    if date:
        env["GIT_AUTHOR_DATE"] = date
        env["GIT_COMMITTER_DATE"] = date
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, check=False, env=env,
    )
    if check_rc and res.returncode != 0:
        raise AssertionError(f"git {args} in {repo} failed ({res.returncode}): {res.stderr or res.stdout}")
    return res


def init_release_repo(root: Path, version: str = "0.1.0") -> tuple[Path, Path]:
    origin = root / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    seed = root / "seed"
    subprocess.run(["git", "init", "-q", "-b", "main", str(seed)], check=True)
    (seed / "manifest.json").write_text(json.dumps({"version": version}) + "\n", encoding="utf-8")
    (seed / "widget.py").write_text(
        "\n".join(f"line_{i} = {i}" for i in range(1, 13)) + "\n", encoding="utf-8"
    )
    (seed / "other.py").write_text("value = 'stock'\n", encoding="utf-8")
    (seed / "docs" / "library" / "skills" / "demo").mkdir(parents=True)
    (seed / "docs" / "library" / "skills" / "demo" / "SKILL.md").write_text("# Demo\n", encoding="utf-8")
    git(seed, "add", "-A")
    git(seed, "commit", "-qm", f"Release {version}", date="2026-01-01T00:00:00Z")
    git(seed, "tag", "-a", version, "-m", f"Release {version}", date="2026-01-01T00:00:00Z")
    git(seed, "push", "-q", str(origin), "main", "--tags")
    checkout = root / "checkout"
    subprocess.run(["git", "clone", "-q", str(origin), str(checkout)], check=True)
    git(checkout, "config", "loam.localMain", "true")
    return origin, checkout


class _FakeWriter:
    def __init__(self):
        self.chunks = []

    def write(self, data):
        self.chunks.append(data)

    async def drain(self):
        return None

    def parsed(self):
        raw = b"".join(self.chunks).decode("utf-8")
        head, body = raw.split("\r\n\r\n", 1)
        return int(head.split()[1]), json.loads(body)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="loam-pr-contrib-test-"))
    try:
        cfg = tmp / "loam.toml"
        cfg.write_text(
            f'[paths]\n'
            f'home = "{tmp}"\n'
            f'root = "{tmp}/checkout"\n'
            f'vault = "{tmp}/vault"\n'
            f'workspaces = "{tmp}/workspaces"\n'
            f'state = "{tmp}/state"\n'
            f'logs = "{tmp}/logs"\n'
            f'plugins = "{tmp}/plugins"\n'
            f'[owner]\n'
            f'name = "River Sample"\n'
            f'id = "river"\n'
            f'[edge]\n'
            f'domain = "river.example.net"\n'
            f'[feedback]\n'
            f'repo = "test/loam"\n',
            encoding="utf-8",
        )
        os.environ["LOAM_CONFIG"] = str(cfg)
        os.environ["LOAM_AGENT"] = "wren"
        for k in ("LOAM_JOB_TREE", "LOAM_JOB_CANONICAL", "LOAM_THREADS_STATE", "LOAM_VAULT", "LOAM_AI_LABS"):
            os.environ.pop(k, None)
        (tmp / "vault").mkdir(parents=True, exist_ok=True)
        (tmp / "workspaces" / "iris").mkdir(parents=True, exist_ok=True)
        (tmp / "workspaces" / "iris" / "agent.json").write_text(
            json.dumps({"id": "iris", "name": "Iris"}) + "\n", encoding="utf-8"
        )
        (tmp / "logs").mkdir(parents=True, exist_ok=True)
        (tmp / "plugins").mkdir(parents=True, exist_ok=True)

        origin, checkout = init_release_repo(tmp, "0.1.0")
        base_tag_sha = git(checkout, "rev-parse", "refs/tags/0.1.0^{commit}").stdout.strip()

        # Import Loam modules after LOAM_CONFIG is set.
        import loam_attention as attention
        import loam_cards as cards
        import loam_config as lc
        import loam_engineer as eng
        import loam_feedback as fb
        import loam_git_identity as git_id
        import loam_github_app as gh
        import loam_offline as offline
        import loam_pr_contribution as prc
        import loam_pr_target as pr_target
        import loam_report_delivery as delivery
        import loam_threads as threads
        import loam_update as up
        from loam_report_relay import Relay

        # Build test user identity strictly via loam_git_identity.noreply (no literal noreply).
        UID_ADA = 424242
        LOGIN_ADA = "ada-dev"
        NAME_ADA = "Ada Lovelace"
        EMAIL_ADA = git_id.noreply(UID_ADA, LOGIN_ADA)
        SIGNOFF_ADA = f"Signed-off-by: {NAME_ADA} <{EMAIL_ADA}>"
        AGREEMENT_ADA = f"Contributor-agreement: {prc.CLA_ID} {NAME_ADA} <{EMAIL_ADA}>"

        UID_BOB = 515151
        LOGIN_BOB = "bob-dev"
        NAME_BOB = "Bob Maker"

        # Fake GitHub server + bare remotes folder
        remotes_root = tmp / "remotes"
        remotes_root.mkdir()

        def ensure_bare_fork(full_name: str) -> Path:
            dest = remotes_root / f"{full_name}.git"
            if not dest.exists():
                dest.parent.mkdir(parents=True, exist_ok=True)
                subprocess.run(["git", "clone", "-q", "--bare", str(origin), str(dest)], check=True)
            return dest

        class FakeGH:
            user = {"id": UID_ADA, "login": LOGIN_ADA, "name": NAME_ADA}
            fork_status = 202
            pull_status = 201
            comment_status = 201
            forks_created: list[str] = []
            fork_bodies: list[dict] = []
            pulls_opened: list[dict] = []
            pulls_by_num: dict[int, dict] = {}
            comments_posted: list[dict] = []
            next_pr = 17
            existing_forks: dict[str, dict] = {}
            api_calls: list[tuple[str, str, str]] = []
            added_to_inst: list[int] = []

        class GHHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send_json(self, code: int, payload) -> None:
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):  # noqa: N802
                auth = self.headers.get("Authorization", "")
                FakeGH.api_calls.append(("GET", self.path, auth))
                path, _, qs = self.path.partition("?")
                if path == "/user":
                    return self.send_json(200, FakeGH.user)
                if path == "/user/repos":
                    return self.send_json(200, list(FakeGH.existing_forks.values()))
                parts = path.strip("/").split("/")
                if len(parts) == 3 and parts[0] == "repos":
                    fn = f"{parts[1]}/{parts[2]}".lower()
                    if fn in FakeGH.existing_forks:
                        return self.send_json(200, FakeGH.existing_forks[fn])
                    return self.send_json(404, {"message": "Not Found"})
                if len(parts) == 4 and parts[0] == "repos" and parts[3] == "pulls":
                    import urllib.parse
                    params = urllib.parse.parse_qs(qs)
                    want_head = (params.get("head") or [""])[0].lower()
                    want_state = (params.get("state") or ["open"])[0]
                    matches = []
                    for pr in FakeGH.pulls_by_num.values():
                        label = (pr.get("head") or {}).get("label", "").lower()
                        if want_head and label != want_head:
                            continue
                        if want_state != "all" and pr.get("state") != want_state:
                            continue
                        matches.append(pr)
                    return self.send_json(200, matches)
                if len(parts) == 5 and parts[0] == "repos" and parts[3] == "pulls":
                    num = int(parts[4])
                    pr = FakeGH.pulls_by_num.get(num)
                    return self.send_json(200, pr) if pr else self.send_json(404, {"message": "Not Found"})
                return self.send_json(404, {"message": "Not Found"})

            def do_POST(self):  # noqa: N802
                auth = self.headers.get("Authorization", "")
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                body = json.loads(raw) if raw else {}
                FakeGH.api_calls.append(("POST", self.path, auth))
                parts = self.path.strip("/").split("/")
                if len(parts) == 4 and parts[0] == "repos" and parts[3] == "forks":
                    FakeGH.fork_bodies.append(body)
                    if FakeGH.fork_status in (403, 404):
                        return self.send_json(FakeGH.fork_status, {"message": "Resource not accessible by integration"})
                    fn = f"{FakeGH.user['login']}/{parts[2]}"
                    ensure_bare_fork(fn)
                    rec = {
                        "id": 9001,
                        "name": parts[2],
                        "full_name": fn,
                        "fork": True,
                        "owner": {"login": FakeGH.user["login"]},
                        "parent": {"full_name": f"{parts[1]}/{parts[2]}"},
                    }
                    FakeGH.existing_forks[fn.lower()] = rec
                    FakeGH.forks_created.append(fn)
                    return self.send_json(FakeGH.fork_status, rec)
                if len(parts) == 4 and parts[0] == "repos" and parts[3] == "pulls":
                    if FakeGH.pull_status in (403, 404):
                        return self.send_json(FakeGH.pull_status, {"message": "Resource not accessible by integration"})
                    num = FakeGH.next_pr
                    FakeGH.next_pr += 1
                    repo_fn = f"{parts[1]}/{parts[2]}"
                    pr = {
                        "number": num,
                        "state": "open",
                        "title": body.get("title"),
                        "body": body.get("body"),
                        "html_url": f"https://github.com/{repo_fn}/pull/{num}",
                        "head": {"label": body.get("head"), "ref": body.get("head", "").split(":")[-1]},
                        "base": {"ref": body.get("base")},
                        "user": {"id": FakeGH.user["id"], "login": FakeGH.user["login"]},
                    }
                    FakeGH.pulls_opened.append(body)
                    FakeGH.pulls_by_num[num] = pr
                    return self.send_json(201, pr)
                if len(parts) == 6 and parts[0] == "repos" and parts[3] == "issues" and parts[5] == "comments":
                    if FakeGH.comment_status != 201:
                        return self.send_json(FakeGH.comment_status, {"message": "Resource not accessible by integration"})
                    cid = len(FakeGH.comments_posted) + 1
                    FakeGH.comments_posted.append({"number": int(parts[4]), "body": body.get("body")})
                    return self.send_json(201, {
                        "id": cid,
                        "html_url": f"https://github.com/{parts[1]}/{parts[2]}/pull/{parts[4]}#issuecomment-{cid}",
                    })
                return self.send_json(404, {"message": "Not Found"})

            def do_PUT(self):  # noqa: N802
                parts = self.path.strip("/").split("/")
                if parts[:2] == ["user", "installations"] and parts[3:4] == ["repositories"]:
                    FakeGH.added_to_inst.append(int(parts[4]))
                    return self.send_json(204, {})
                return self.send_json(404, {"message": "Not Found"})

        srv = ThreadingHTTPServer(("127.0.0.1", 0), GHHandler)
        fake_api = f"http://127.0.0.1:{srv.server_port}"
        threading.Thread(target=srv.serve_forever, daemon=True).start()

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        ).decode()

        orig_gh = (gh.STORE_DIR, gh.STORE_PATH, gh.LOCK_PATH, gh.API, gh.WEB)
        orig_prc = (prc.REMOTE_BASE, prc.FORK_READY_TRIES, prc.FORK_READY_WAIT_S)
        orig_target_api = pr_target.API

        try:
            gh.STORE_DIR = lc.STATE / "github"
            gh.STORE_PATH = gh.STORE_DIR / "integration.json"
            gh.LOCK_PATH = gh.STORE_DIR / "integration.lock"
            gh.API = fake_api
            gh.WEB = "https://github.com"
            pr_target.API = fake_api
            prc.REMOTE_BASE = str(remotes_root)
            prc.FORK_READY_TRIES = 2
            prc.FORK_READY_WAIT_S = 0.01

            def connect_github(login: str = LOGIN_ADA, token: str = "ghu_test_tok", selection: str = "all"):
                gh.save({
                    "app": {"id": 1, "slug": "test-loam-app", "client_id": "Iv1", "client_secret": "s", "pem": pem},
                    "installation": {"installation_id": 77, "account": login, "repository_selection": selection},
                    "user": {"login": login, "token": token, "token_expires_at": "2099-01-01T00:00:00Z"},
                })

            # ---------------------------------------------------------------
            # 1. Local install makes TWO commits: L1 (unrelated) and L2 (the fix)
            # ---------------------------------------------------------------
            (checkout / "other.py").write_text("value = 'local-only-tweak'\n", encoding="utf-8")
            git(checkout, "add", "other.py")
            git(checkout, "commit", "-qm", "Local tweak not for upstream")
            l1 = git(checkout, "rev-parse", "HEAD").stdout.strip()

            lines = (checkout / "widget.py").read_text(encoding="utf-8").splitlines()
            lines[4] = "line_5 = 500  # fixed\ntoken = user_token()\nmatrix = [[1, 2]]\nurl = 'https://github.com/loamhq/loam/issues?page=1'"
            (checkout / "widget.py").write_text("\n".join(lines) + "\n", encoding="utf-8")
            git(checkout, "add", "widget.py")
            # Intentionally include provider co-author AND pre-existing Signed-off-by / Contributor-agreement to confirm all are stripped at prepare!
            git(checkout, "commit", "-qm",
                "Fix line_5 calculation\n\n"
                "Co-authored-by: Codex <codex@openai.com>\n"
                "Signed-off-by: Someone Early <early@example.test>\n"
                "Contributor-agreement: CLA-1.0 Someone Early <early@example.test>\n")
            l2 = git(checkout, "rev-parse", "HEAD").stdout.strip()

            # ---------------------------------------------------------------
            # 2. No-GitHub fallback (still builds preview, refuses send; --patch relay works)
            # ---------------------------------------------------------------
            disconnected_pr = delivery.save(prc.prepare(
                title="Fix line_5 for River Sample reported by wren",
                body="Ensure line_5 returns 500 even on river.example.net.",
                commits=[l2],
                tests="python3 -c 'print(1)' -> ok",
                repo_dir=checkout,
            ), topic="report:line5-fix")
            check("no-GitHub PR preview saves with github_connected=False and no signoff",
                  disconnected_pr["github_connected"] is False
                  and disconnected_pr["account"] is None
                  and disconnected_pr["signoff"] is None
                  and "River" not in disconnected_pr["title"]
                  and "wren" not in disconnected_pr["title"]
                  and "river.example.net" not in disconnected_pr["body"],
                  repr((disconnected_pr["title"], disconnected_pr["github_connected"])))
            try:
                delivery.send_pr(disconnected_pr["id"], True)
                check("sending no-GitHub preview refused", False, "did not raise")
            except prc.ContributionError as exc:
                check("sending no-GitHub preview refused with code=no_github", exc.code == "no_github", exc.code)

            # Confirm `loam report bug --patch` via relay still works without GitHub!
            relay_issues = []
            with Relay(0, "test/loam", tmp / "relay.db", lambda r, p: (relay_issues.append((r, p)), 91)[1]) as r_srv:
                r_th = threading.Thread(target=r_srv.serve_forever, daemon=True)
                r_th.start()
                r_url = f"http://127.0.0.1:{r_srv.server_port}/v1/reports"
                orig_get = lc.get
                with patch.object(lc, "get", side_effect=lambda k, d=None: r_url if k == "feedback.relay" else orig_get(k, d)):
                    patch_draft = delivery.save(fb.draft(
                        "bug", "line_5 wrong", "Returns 5 instead of 500.",
                        patch=f"{l1}..{l2}", diagnostics=False,
                    ))
                    sent_issue = delivery.send(patch_draft["id"], True)
                r_srv.shutdown()
                r_th.join()
            check("loam report bug --patch through relay keeps working without GitHub",
                  sent_issue == "https://github.com/test/loam/issues/91"
                  and "line_5 = 500" in relay_issues[0][1]["body"]
                  and "local-only-tweak" not in relay_issues[0][1]["body"],
                  repr(sent_issue))

            # ---------------------------------------------------------------
            # 3. Privacy scrub holds private names in commit message, path, and added line
            # ---------------------------------------------------------------
            bad_repo = tmp / "bad-scrub"
            subprocess.run(["git", "clone", "-q", str(origin), str(bad_repo)], check=True)

            # 3a. Private name in commit message
            (bad_repo / "other.py").write_text("value = 'clean'\n", encoding="utf-8")
            git(bad_repo, "add", "other.py")
            git(bad_repo, "commit", "-qm", "Fix bug for River Sample")
            bad_msg = git(bad_repo, "rev-parse", "HEAD").stdout.strip()
            try:
                prc.prepare(title="Clean", body="Clean.", commits=[bad_msg], repo_dir=bad_repo,
                            github_info={"connected": False})
                check("scrub holds private name in commit message", False, "did not raise")
            except prc.ContributionError as exc:
                check("scrub holds private name in commit message",
                      exc.code == "privacy" and "message line 1" in str(exc) and "your name" in str(exc),
                      str(exc))

            # 3b. Private name in changed file path
            git(bad_repo, "reset", "--hard", "-q", base_tag_sha)
            (bad_repo / "wren_helper.py").write_text("x = 1\n", encoding="utf-8")
            git(bad_repo, "add", "wren_helper.py")
            git(bad_repo, "commit", "-qm", "Add helper module")
            bad_path = git(bad_repo, "rev-parse", "HEAD").stdout.strip()
            try:
                prc.prepare(title="Clean", body="Clean.", commits=[bad_path], repo_dir=bad_repo,
                            github_info={"connected": False})
                check("scrub holds private name in file path", False, "did not raise")
            except prc.ContributionError as exc:
                check("scrub holds private name in file path",
                      exc.code == "privacy" and "path" in str(exc) and "an agent's name" in str(exc),
                      str(exc))

            # 3c. Install-private box.md path
            git(bad_repo, "reset", "--hard", "-q", base_tag_sha)
            (bad_repo / "engineer" / "memory").mkdir(parents=True)
            (bad_repo / "engineer" / "memory" / "box.md").write_text("host note\n", encoding="utf-8")
            git(bad_repo, "add", "-f", "engineer/memory/box.md")
            git(bad_repo, "commit", "-qm", "Add local note")
            bad_box = git(bad_repo, "rev-parse", "HEAD").stdout.strip()
            try:
                prc.prepare(title="Clean", body="Clean.", commits=[bad_box], repo_dir=bad_repo,
                            github_info={"connected": False})
                check("scrub holds install-private engineer/memory/box.md", False, "did not raise")
            except prc.ContributionError as exc:
                check("scrub holds install-private engineer/memory/box.md",
                      exc.code == "privacy" and "install-private file" in str(exc), str(exc))

            # 3d. Private name in added line (without silently rewriting code)
            git(bad_repo, "reset", "--hard", "-q", base_tag_sha)
            (bad_repo / "other.py").write_text("owner = 'River Sample'\n", encoding="utf-8")
            git(bad_repo, "add", "other.py")
            git(bad_repo, "commit", "-qm", "Update default value")
            bad_line = git(bad_repo, "rev-parse", "HEAD").stdout.strip()
            try:
                prc.prepare(title="Clean", body="Clean.", commits=[bad_line], repo_dir=bad_repo,
                            github_info={"connected": False})
                check("scrub holds private name in added line", False, "did not raise")
            except prc.ContributionError as exc:
                check("scrub holds private name in added line",
                      exc.code == "privacy" and "other.py:1" in str(exc) and "your name" in str(exc)
                      and "without rewriting code" in str(exc),
                      str(exc))
            check("added line was NOT silently rewritten in checkout",
                  (bad_repo / "other.py").read_text(encoding="utf-8") == "owner = 'River Sample'\n")

            # 3e. Secret / email / domain / home path in added line
            for label, code_text, expect in [
                ("email in added line", "contact = 'alice@example.org'\n", "an e-mail address"),
                ("domain in added line", "host = 'app.river.example.net'\n", "web address"),
                ("home path in added line", "p = '/home/someone/notes.txt'\n", "path on this server"),
                ("quoted token in added line", "token = 'supersecretvalue123'\n", "a key or a token"),
                ("non-loopback IP in added line", "ip = '198.51.100.7'\n", "an IP address"),
            ]:
                git(bad_repo, "reset", "--hard", "-q", base_tag_sha)
                (bad_repo / "other.py").write_text(code_text, encoding="utf-8")
                git(bad_repo, "add", "other.py")
                git(bad_repo, "commit", "-qm", "Neutral subject")
                sha_x = git(bad_repo, "rev-parse", "HEAD").stdout.strip()
                try:
                    prc.prepare(title="Clean", body="Clean.", commits=[sha_x], repo_dir=bad_repo,
                                github_info={"connected": False})
                    check(f"scrub holds {label}", False, "did not raise")
                except prc.ContributionError as exc:
                    check(f"scrub holds {label}", exc.code == "privacy" and expect in str(exc), str(exc))

            # ---------------------------------------------------------------
            # 4. Connected GitHub: prepare ONLY L2, run tests on isolated branch, verify NO sign-off yet
            # ---------------------------------------------------------------
            connect_github(LOGIN_ADA)
            git(checkout, "branch", "feature-line5", l2)
            pr1 = delivery.save(prc.prepare(
                title="Fix line_5 calculation for River",
                body="line_5 should equal 500 (found by wren).",
                commits=[l2],
                source_branch="feature-line5",
                run_tests_cmd="python3 -c \"assert open('other.py').read().strip() == \\\"value = 'stock'\\\"; assert 'line_5 = 500' in open('widget.py').read()\"",
                screens="None (runtime only).",
                repo_dir=checkout,
            ), topic="report:fix-line5")

            bare_prs = prc.prs_repo()
            staged_msg = git(bare_prs, "show", "-s", "--format=%B", pr1["head_sha"]).stdout
            check("preparation isolates ONLY L2 (other.py untouched, tests proved stock other.py)",
                  pr1["files"] == ["widget.py"]
                  and pr1["test_run"]["ok"] is True
                  and "local-only-tweak" not in pr1["diff"]
                  and "line_5 = 500" in pr1["diff"]
                  and "token = user_token()" in pr1["diff"],
                  repr(pr1["files"]))
            check("PR body follows template, states Loam/owner attribution, names no agent",
                  "**What must be true after this**" in pr1["body"]
                  and "**How it was checked**" in pr1["body"]
                  and "**Changed screens**" in pr1["body"]
                  and "Prepared by the owner's Loam install and sent by its owner" in pr1["body"]
                  and "wren" not in pr1["body"] and "River" not in pr1["title"],
                  pr1["body"][:250])
            check("staged commit has NO Signed-off-by, NO Contributor-agreement, and NO provider trailer before Send",
                  not prc.DCO_RE.search(staged_msg)
                  and not prc.CLA_LINE_RE.search(staged_msg)
                  and "Co-authored-by" not in staged_msg
                  and pr1["signoff_applied"] is False
                  and pr1["agreement_applied"] is False
                  and pr1["signoff"] == SIGNOFF_ADA
                  and pr1["agreement"] == AGREEMENT_ADA
                  and pr1["agreement_id"] == "CLA-1.0"
                  and pr1["agreement_version"] == "1.0"
                  and pr1["will_create_fork"] is True
                  and pr1["base_label"] == "release 0.1.0",
                  repr((staged_msg, pr1["signoff"], pr1.get("agreement"), pr1["will_create_fork"])))
            st_open = delivery.status_for_card(pr1["id"])
            check("status_for_card includes agreement metadata and full CLA text when open",
                  st_open["agreement_id"] == "CLA-1.0"
                  and st_open["agreement_version"] == "1.0"
                  and st_open["agreement_changed"] is False
                  and st_open["agreement_url"].endswith("/blob/main/CLA.md")
                  and bool(st_open.get("agreement_text")),
                  repr({k: st_open.get(k) for k in ("agreement_id", "agreement_version", "agreement_changed", "agreement_url")}))
            # Stale pre-CLA (0.2.54-style) saved draft is flagged and refused at Send
            stale_draft = {k: v for k, v in pr1.items() if not k.startswith("agreement")}
            stale_draft["id"] = "0254deadbeef0001"
            delivery.save(stale_draft, topic="report:stale-0254")
            check("status_for_card flags pre-CLA 0.2.54 preview as agreement_changed",
                  delivery.status_for_card("0254deadbeef0001")["agreement_changed"] is True)
            try:
                delivery.send_pr("0254deadbeef0001", True)
                check("send refuses pre-CLA 0.2.54 preview", False, "did not raise")
            except prc.ContributionError as exc:
                check("send refuses pre-CLA 0.2.54 preview with agreement_changed",
                      exc.code == "agreement_changed", repr((exc.code, str(exc))))
            check("card fence is the standard two-line ```card report=<id> topic=...",
                  pr1["card"] == f"```card report={pr1['id']} topic=report:fix-line5\n```",
                  repr(pr1["card"]))

            # Changed draft gets a distinct preview ID
            pr1_edited = prc.prepare(
                title="Fix line_5 calculation (edited)",
                body="line_5 should equal 500.",
                commits=[l2],
                repo_dir=checkout,
            )
            check("changed draft produces a fresh preview ID", pr1_edited["id"] != pr1["id"])

            # ---------------------------------------------------------------
            # 5. Refusals before Send: no --yes, moved source branch, moved staged ref, changed account
            # ---------------------------------------------------------------
            try:
                delivery.send_pr(pr1["id"], False)
                check("send without yes refused", False, "did not raise")
            except prc.ContributionError as exc:
                check("send without yes refused and nothing forked/pushed",
                      exc.code == "needs_yes" and not FakeGH.forks_created and not FakeGH.pulls_opened,
                      exc.code)

            # Move source branch ref
            git(checkout, "update-ref", "refs/heads/feature-line5", l1)
            try:
                delivery.send_pr(pr1["id"], True)
                check("send refuses moved source branch", False, "did not raise")
            except prc.ContributionError as exc:
                check("send refuses moved source branch", exc.code == "branch_moved", str(exc))
            check("status_for_card flags branch_moved", delivery.status_for_card(pr1["id"])["branch_moved"] is True)
            git(checkout, "update-ref", "refs/heads/feature-line5", l2)

            # Move staged ref in prs.git
            git(bare_prs, "update-ref", pr1["draft_ref"], base_tag_sha)
            try:
                delivery.send_pr(pr1["id"], True)
                check("send refuses moved staged ref in prs.git", False, "did not raise")
            except prc.ContributionError as exc:
                check("send refuses moved staged ref in prs.git", exc.code == "branch_moved", str(exc))
            git(bare_prs, "update-ref", pr1["draft_ref"], pr1["head_sha"])

            # Switch connected account
            FakeGH.user = {"id": UID_BOB, "login": LOGIN_BOB, "name": NAME_BOB}
            try:
                delivery.send_pr(pr1["id"], True)
                check("send refuses changed GitHub account", False, "did not raise")
            except prc.ContributionError as exc:
                check("send refuses changed GitHub account", exc.code == "account_changed", str(exc))
            FakeGH.user = {"id": UID_ADA, "login": LOGIN_ADA, "name": NAME_ADA}

            # Fork 403 returns fork_required + fork_url
            FakeGH.fork_status = 403
            try:
                delivery.send_pr(pr1["id"], True)
                check("fork 403 returns fork_required", False, "did not raise")
            except prc.ContributionError as exc:
                check("fork 403 returns fork_required + fork_url",
                      exc.code == "fork_required" and exc.detail.get("fork_url") == "https://github.com/test/loam/fork",
                      repr((exc.code, exc.detail)))
            FakeGH.fork_status = 202

            # ---------------------------------------------------------------
            # 6. Direct Send (POST /forks -> 202, push -> 0, POST /pulls -> 201)
            # ---------------------------------------------------------------
            sent1 = delivery.send_pr(pr1["id"], True)
            fork_bare = remotes_root / f"{LOGIN_ADA}/loam.git"
            pushed_sha = git(fork_bare, "rev-parse", f"refs/heads/{sent1['head_branch']}").stdout.strip()
            pushed_meta = git(fork_bare, "show", "-s", "--format=%an%x1f%ae%x1f%cn%x1f%ce%x1f%B", pushed_sha).stdout
            an, ae, cn, ce, pmsg = pushed_meta.split("\x1f", 4)
            pushed_diff = git(fork_bare, "diff", "--no-color", base_tag_sha, pushed_sha).stdout
            check("direct send forks (default_branch_only), pushes signed branch, opens PR #17",
                  sent1["state"] == "sent" and sent1["number"] == 17
                  and sent1["url"] == "https://github.com/test/loam/pull/17"
                  and FakeGH.forks_created == [f"{LOGIN_ADA}/loam"]
                  and FakeGH.fork_bodies[-1] == {"default_branch_only": True}
                  and FakeGH.pulls_opened[-1]["head"] == f"{LOGIN_ADA}:{sent1['head_branch']}",
                  repr(sent1))
            check("pushed commit carries owner's resolved GitHub identity, DCO Signed-off-by, and CLA-1.0 trailer",
                  (an, ae, cn, ce) == (NAME_ADA, EMAIL_ADA, NAME_ADA, EMAIL_ADA)
                  and SIGNOFF_ADA in pmsg
                  and AGREEMENT_ADA in pmsg
                  and bool(prc.DCO_RE.search(pmsg))
                  and bool(prc.CLA_RE.search(pmsg))
                  and prc.pr_terms.check_commits(
                      [{"sha": pushed_sha, "subject": "Fix line_5 calculation",
                        "author_name": an, "author_email": ae, "body": pmsg}],
                      pr_user=prc.pr_terms.BOT_LOGIN,
                      base_repo="loamhq/loam",
                      head_repo=f"{LOGIN_ADA}/loam",
                  )["ok"] is True
                  and sent1.get("agreement") == AGREEMENT_ADA
                  and sent1.get("agreement_id") == "CLA-1.0"
                  and pushed_diff == pr1["diff"],
                  repr((an, ae, pmsg)))
            staged_after = git(bare_prs, "show", "-s", "--format=%B", pr1["draft_ref"]).stdout
            check("unsigned staged ref in prs.git stays untouched without sign-off or agreement",
                  not prc.DCO_RE.search(staged_after)
                  and not any(prc.CLA_LINE_RE.match(ln) for ln in staged_after.splitlines()))
            # Idempotent second send
            sent1_again = delivery.send_pr(pr1["id"], True)
            check("second send is idempotent (no duplicate PR)",
                  sent1_again["number"] == 17 and len(FakeGH.pulls_opened) == 1)

            # ---------------------------------------------------------------
            # 7. Real-world cross-repo 403 on POST /pulls -> pushed + compare URL + discovery
            # ---------------------------------------------------------------
            FakeGH.pull_status = 403
            pr2 = delivery.save(prc.prepare(
                title="Second clean PR via compare page",
                body="Explains the change.",
                commits=[l2],
                branch="compare-fallback-branch",
                repo_dir=checkout,
            ), topic="report:compare-fallback")
            check("existing fork detected (will_create_fork=False)", pr2["will_create_fork"] is False)
            pushed2 = delivery.send_pr(pr2["id"], True)
            check("403 on POST /pulls returns state=pushed with prefilled compare_url",
                  pushed2["state"] == "pushed"
                  and pushed2["compare_url"].startswith(
                      f"https://github.com/test/loam/compare/main...{LOGIN_ADA}:compare-fallback-branch?expand=1"
                  )
                  and pushed2["compare_fits"] is True
                  and git(fork_bare, "rev-parse", "refs/heads/compare-fallback-branch").stdout.strip() == pushed2["head_sha"],
                  repr(pushed2))
            check("status_for_card reports pushed before owner clicks Create PR",
                  delivery.status_for_card(pr2["id"])["state"] == "pushed")
            # Long body falls back under URL_LIMIT with compare_fits=False
            long_url, long_fits = prc.compare_url("test/loam", "main", f"{LOGIN_ADA}/loam", "b", "T", "x" * 9000)
            check("long compare_url capped under URL_LIMIT with fits=False",
                  not long_fits and len(long_url) <= fb.URL_LIMIT, repr((long_fits, len(long_url))))
            # Simulate owner clicking Create pull request on GitHub (PR #18 appears publicly)
            FakeGH.pulls_by_num[18] = {
                "number": 18,
                "state": "open",
                "title": pr2["title"],
                "html_url": "https://github.com/test/loam/pull/18",
                "head": {"label": f"{LOGIN_ADA}:compare-fallback-branch", "ref": "compare-fallback-branch"},
                "base": {"ref": "main"},
                "user": {"id": UID_ADA, "login": LOGIN_ADA},
            }
            discovered = delivery.discover_pr(pr2["id"])
            check("unauthenticated discover_pr finds #18 and updates card to sent",
                  discovered is not None and discovered["number"] == 18
                  and delivery.status_for_card(pr2["id"])["state"] == "sent"
                  and delivery.status_for_card(pr2["id"])["pr_url"] == "https://github.com/test/loam/pull/18",
                  repr(discovered))
            FakeGH.pull_status = 201

            # ---------------------------------------------------------------
            # 8. Updates #17 (loam_pr_target + engineer-job note + fast-forward + 403 reply fallback)
            # ---------------------------------------------------------------
            platform_proj = eng.Project(name="Loam", root=checkout, jobs=tmp / "jobs",
                                        platform=True, record={"name": "Loam"})
            check("loam_pr_target refuses untracked PR on platform project",
                  "not a tracked upstream contribution" in (pr_target.refusal(platform_proj, "Updates #999: nope") or ""))
            check("loam_pr_target accepts open tracked PR #17 on platform project",
                  pr_target.refusal(platform_proj, "Updates #17: address review") is None)
            ej_loader = importlib.machinery.SourceFileLoader("ej_pr_test", str(AGENTS / "bin" / "engineer-job"))
            ej_spec = importlib.util.spec_from_loader("ej_pr_test", ej_loader)
            ej_mod = importlib.util.module_from_spec(ej_spec)
            ej_loader.exec_module(ej_mod)
            tnote = ej_mod.tree_note(
                platform_proj,
                {"path": str(checkout), "branch": "job/20261206-170000-12345678",
                 "canonical": str(checkout), "opened": "new", "job": "20261206-170000-12345678"},
                "Updates #17: tighten guard",
            )
            check("engineer-job tree_note instructs `loam report pr --update 17` and fresh card",
                  "loam report pr --update 17" in tnote and "fresh card" in tnote)

            # Create follow-up commit L3 locally
            wtext = (checkout / "widget.py").read_text(encoding="utf-8") + "line_13 = 13\n"
            (checkout / "widget.py").write_text(wtext, encoding="utf-8")
            git(checkout, "add", "widget.py")
            git(checkout, "commit", "-qm", "Add line_13 per review")
            l3 = git(checkout, "rev-parse", "HEAD").stdout.strip()

            upd_preview = delivery.save(prc.prepare(
                updates_pr=17,
                body="Added line_13 as requested.",
                commits=[l3],
                reply="Added line_13 and re-ran tests — thanks!",
                repo_dir=checkout,
            ))
            FakeGH.comment_status = 403
            upd_res = delivery.send_pr(upd_preview["id"], True)
            FakeGH.comment_status = 201
            new_fork_sha = git(fork_bare, "rev-parse", f"refs/heads/{sent1['head_branch']}").stdout.strip()
            check("Updates #17 fast-forwards same fork branch and reports manual reply on 403",
                  upd_res["state"] == "sent" and upd_res["updated"] is True
                  and upd_res["number"] == 17
                  and git(fork_bare, "merge-base", "--is-ancestor", pushed_sha, new_fork_sha, check_rc=False).returncode == 0
                  and new_fork_sha != pushed_sha
                  and prc.DCO_RE.search(git(fork_bare, "show", "-s", "--format=%B", new_fork_sha).stdout)
                  and prc.CLA_RE.search(git(fork_bare, "show", "-s", "--format=%B", new_fork_sha).stdout)
                  and upd_res["reply"]["state"] == "manual"
                  and "Added line_13" in upd_res["reply"]["text"],
                  repr(upd_res))

            # Diverged remote head refuses without force-pushing
            (checkout / "widget.py").write_text(wtext + "line_14 = 14\n", encoding="utf-8")
            git(checkout, "add", "widget.py")
            git(checkout, "commit", "-qm", "Add line_14")
            l4 = git(checkout, "rev-parse", "HEAD").stdout.strip()
            div_preview = delivery.save(prc.prepare(updates_pr=17, commits=[l4], repo_dir=checkout))
            # Advance fork branch independently with another commit
            side = tmp / "side"
            subprocess.run(["git", "clone", "-q", "-b", sent1["head_branch"], str(fork_bare), str(side)], check=True)
            (side / "extra.txt").write_text("remote edit\n", encoding="utf-8")
            git(side, "add", "extra.txt")
            git(side, "commit", "-qm", "Remote commit")
            git(side, "push", "-q", "origin", sent1["head_branch"])
            remote_moved = git(fork_bare, "rev-parse", f"refs/heads/{sent1['head_branch']}").stdout.strip()
            try:
                delivery.send_pr(div_preview["id"], True)
                check("Updates #17 refuses non-fast-forward without force push", False, "did not raise")
            except prc.ContributionError as exc:
                check("Updates #17 refuses non-fast-forward without force push",
                      exc.code == "not_fast_forward"
                      and git(fork_bare, "rev-parse", f"refs/heads/{sent1['head_branch']}").stdout.strip() == remote_moved,
                      str(exc))

            # ---------------------------------------------------------------
            # 9. Nightly follow-up: comment, changes_requested, merged, closed
            # ---------------------------------------------------------------
            attention.STATE = tmp / "attention"
            heard: list[str] = []

            def fake_notify(line, **kwargs):
                heard.append(line)
                return attention.tell(line, kick=False, **kwargs)

            pr17_state = {"number": 17, "state": "open", "merged": False, "comments": 1, "review_comments": 0,
                          "labels": [], "user": {"id": UID_ADA}}
            pr17_comments = [
                {"id": 10, "author_association": "OWNER", "user": {"id": UID_ADA, "type": "User"}},  # self: ignored
                {"id": 11, "author_association": "MEMBER", "user": {"id": 999, "type": "Bot"}},     # bot: ignored
                {"id": 12, "author_association": "MEMBER", "user": {"id": 777, "type": "User"}},    # maintainer!
            ]
            pr17_reviews: list[dict] = []
            pr18_state = {"number": 18, "state": "open", "merged": False, "comments": 0, "review_comments": 0,
                          "labels": [], "user": {"id": UID_ADA}}

            def fake_public_get(path: str):
                if path == "/repos/test/loam/pulls/17":
                    return pr17_state
                if path.startswith("/repos/test/loam/issues/17/comments?"):
                    return pr17_comments
                if path.startswith("/repos/test/loam/pulls/17/reviews?"):
                    return pr17_reviews
                if path == "/repos/test/loam/pulls/18":
                    return pr18_state
                if path.startswith("/repos/test/loam/pulls/18/reviews?"):
                    return []
                if path == "/repos/test/loam/issues/91":
                    return {"state": "open", "comments": 0, "labels": [], "user": {"id": 1}}
                raise AssertionError(f"unexpected path: {path}")

            delivery.check(fake_public_get, fake_notify)
            delivery.check(fake_public_get, fake_notify)  # quiet repeat
            check("follow-up notifies once for maintainer comment on PR #17",
                  len(heard) == 1 and "#issuecomment-12" in heard[0] and "pull request" in heard[0],
                  repr(heard))

            pr17_reviews.append({"id": 50, "state": "CHANGES_REQUESTED", "body": "Please add a test.",
                                 "author_association": "MEMBER", "user": {"id": 777, "type": "User"}})
            delivery.check(fake_public_get, fake_notify)
            delivery.check(fake_public_get, fake_notify)
            check("follow-up notifies once for CHANGES_REQUESTED review referencing Updates #17",
                  len(heard) == 2 and "asked for a change" in heard[-1]
                  and "Updates #17" in heard[-1] and "#pullrequestreview-50" in heard[-1],
                  repr(heard[-1]))

            pr17_state["state"] = "closed"
            pr17_state["merged"] = True
            pr17_state["merged_at"] = "2026-12-07T01:00:00Z"
            pr18_state["state"] = "closed"
            delivery.check(fake_public_get, fake_notify)
            delivery.check(fake_public_get, fake_notify)  # both stopped polling
            check("follow-up notifies once for merged PR #17 and closed PR #18",
                  len(heard) == 4
                  and any("was merged" in h and "/pull/17" in h for h in heard)
                  and any("closed without merging" in h and "stays on this install" in h and "/pull/18" in h for h in heard),
                  repr(heard))
            check("loam_pr_target refuses now-merged PR #17",
                  "already merged" in (pr_target.refusal(platform_proj, "Updates #17: too late") or ""))

            # ---------------------------------------------------------------
            # 10. Broker GET/POST /v1/threads/<tid>/cards/<cid>/report for PR card
            # ---------------------------------------------------------------
            async def test_broker_pr_card():
                b_loader = importlib.machinery.SourceFileLoader("broker_pr_test", str(AGENTS / "bin" / "session-broker"))
                b_spec = importlib.util.spec_from_loader("broker_pr_test", b_loader)
                bmod = importlib.util.module_from_spec(b_spec)
                b_loader.exec_module(bmod)
                server = bmod.Server.__new__(bmod.Server)
                server.broker = bmod.Broker()
                server.threads = bmod.loam_thread_engine.ThreadEngine(server.broker)
                events = []
                server.threads.publish_card = lambda tid, ev: events.append((tid, ev))

                FakeGH.pull_status = 403
                pr_card_draft = delivery.save(prc.prepare(
                    title="Broker PR card flow",
                    body="Verifies open -> pushed -> discover -> sent.",
                    commits=[l2],
                    branch="broker-pr-branch",
                    repo_dir=checkout,
                ), topic="report:broker-pr")
                meta = threads.create(None, "PR card test")
                tid = meta["id"]
                threads.update(tid, add=["iris"])
                msg = threads.append(tid, "iris", f"Would you like to offer this to Loam?\n\n{pr_card_draft['card']}\n")
                cards.register_message_cards(tid, msg, unattended=True)
                pending = cards.list_pending_cards(thread_id=tid, status="pending", include_inline=True)
                check("unattended PR card appears in pending queue with github.com outside host",
                      len(pending) == 1 and "github.com" in pending[0].get("outside_hosts", []),
                      repr(pending))

                w = _FakeWriter()
                await server.thread_card_report("GET", tid, f"{msg['id']}:0", {}, w)
                st, body = w.parsed()
                check("broker GET PR card returns open state, full diff, and signoff",
                      st == 200 and body["state"] == "open" and body["report"]["kind"] == "pr"
                      and body["report"]["signoff"] == SIGNOFF_ADA and "line_5 = 500" in body["report"]["diff"],
                      repr((st, body.get("state"))))

                w = _FakeWriter()
                await server.thread_card_report("POST", tid, f"{msg['id']}:0", {"action": "send"}, w)
                st, body = w.parsed()
                check("broker POST send on 403 returns state=pushed + compare_url",
                      st == 200 and body["state"] == "pushed" and "broker-pr-branch" in (body.get("compare_url") or ""),
                      repr((st, body.get("state"), body.get("compare_url"))))

                # Decline refused once pushed
                w = _FakeWriter()
                await server.thread_card_report("POST", tid, f"{msg['id']}:0", {"action": "decline"}, w)
                check("broker POST decline refused after push (409)", w.parsed()[0] == 409)

                # Discover before opening -> found=False
                w = _FakeWriter()
                await server.thread_card_report("POST", tid, f"{msg['id']}:0", {"action": "discover"}, w)
                st, body = w.parsed()
                check("broker POST discover returns found=False while not yet opened",
                      st == 200 and body["found"] is False and body["state"] == "pushed")

                # Discover after opening -> transitions to sent
                FakeGH.pulls_by_num[19] = {
                    "number": 19, "state": "open", "title": pr_card_draft["title"],
                    "html_url": "https://github.com/test/loam/pull/19",
                    "head": {"label": f"{LOGIN_ADA}:broker-pr-branch", "ref": "broker-pr-branch"},
                    "base": {"ref": "main"}, "user": {"id": UID_ADA, "login": LOGIN_ADA},
                }
                w = _FakeWriter()
                await server.thread_card_report("POST", tid, f"{msg['id']}:0", {"action": "discover"}, w)
                st, body = w.parsed()
                check("broker POST discover transitions pushed card to sent with PR #19",
                      st == 200 and body["found"] is True and body["state"] == "sent"
                      and body["pr_url"] == "https://github.com/test/loam/pull/19",
                      repr((st, body.get("state"), body.get("pr_url"))))

            asyncio.run(test_broker_pr_card())

            # ---------------------------------------------------------------
            # 11. `loam update` dissolves merged contributions (item 7)
            # ---------------------------------------------------------------
            class FakeBox(up.Box):
                def library(self): return "ok"
                def units(self): return "ok"
                def agents(self): return "ok"
                def providers(self): return "ok"
                def provider_memory(self): return "ok"
                def broker(self): return "ok"
                def gateway(self): return "ok"
                def deploy(self): return "ok"
                def app(self): return "ok"
                def swap_needed(self): return False
                def swap(self): return "ok"
                def host(self): return "ok"

            def make_release(origin_path: Path, work: Path, version: str, mutator):
                if work.exists():
                    shutil.rmtree(work)
                subprocess.run(["git", "clone", "-q", str(origin_path), str(work)], check=True)
                mutator(work)
                (work / "manifest.json").write_text(json.dumps({"version": version}) + "\n", encoding="utf-8")
                git(work, "add", "-A")
                if git(work, "diff", "--cached", "--quiet", check_rc=False).returncode != 0:
                    git(work, "commit", "-qm", f"Bump to {version}", date="2026-02-01T00:00:00Z")
                git(work, "tag", "-a", version, "-m", f"Release {version}", date="2026-02-01T00:00:00Z")
                git(work, "push", "-q", str(origin_path), "main", "--tags")
                return git(work, "rev-parse", "HEAD").stdout.strip()

            # 11a. Rebased onto adjacent line that WOULD conflict under plain git merge!
            u1_dir = tmp / "upd-adjacent"
            u1_dir.mkdir()
            u1_orig, u1_dev = init_release_repo(u1_dir, "0.1.0")
            # Local fix edits line_5
            wlines = (u1_dev / "widget.py").read_text(encoding="utf-8").splitlines()
            wlines[4] = "line_5 = 555"
            (u1_dev / "widget.py").write_text("\n".join(wlines) + "\n", encoding="utf-8")
            git(u1_dev, "add", "widget.py")
            git(u1_dev, "commit", "-qm", "Fix line_5 to 555", date="2026-01-05T00:00:00Z")
            pre_update_sha = git(u1_dev, "rev-parse", "HEAD").stdout.strip()

            def upstream_adjacent(w: Path):
                # Commit 1: edit line_4 (adjacent to line_5!)
                ls = (w / "widget.py").read_text(encoding="utf-8").splitlines()
                ls[3] = "line_4 = 444"
                (w / "widget.py").write_text("\n".join(ls) + "\n", encoding="utf-8")
                git(w, "add", "widget.py")
                git(w, "commit", "-qm", "Upstream edit on line_4", date="2026-01-10T00:00:00Z")
                # Commit 2: contributor's rebased fix on line_5 (different SHA, parent, date,
                # carrying both DCO Signed-off-by and Contributor-agreement: CLA-1.0 trailers
                # while the install's local commit carries neither)
                ls = (w / "widget.py").read_text(encoding="utf-8").splitlines()
                ls[4] = "line_5 = 555"
                (w / "widget.py").write_text("\n".join(ls) + "\n", encoding="utf-8")
                git(w, "add", "widget.py")
                git(
                    w, "commit", "-qm",
                    f"Fix line_5 to 555\n\n{SIGNOFF_ADA}\n{AGREEMENT_ADA}\n",
                    who=(NAME_ADA, EMAIL_ADA), date="2026-01-12T00:00:00Z",
                )

            r020 = make_release(u1_orig, u1_dir / "rel", "0.2.0", upstream_adjacent)
            git(u1_dev, "fetch", "-q", "origin", "+refs/tags/0.2.0:refs/tags/0.2.0")
            raw_mt = git(u1_dev, "merge-tree", "--write-tree", "HEAD", "refs/tags/0.2.0", check_rc=False)
            check("raw git merge-tree conflicts on adjacent rebased edit (proving plain merge alone stops)",
                  raw_mt.returncode == 1, f"rc={raw_mt.returncode}")
            with patch.object(lc, "ROOT", u1_dev), patch.object(up, "STATE", u1_dir / "ustate"):
                check("loam_update.merge_conflicts is empty when rebased contribution dissolves",
                      up.merge_conflicts("0.2.0") == [])
                rec = up.apply("0.2.0", box=FakeBox(), tell=False)
                cur = up.current()
                check("loam update applies cleanly and dissolves local commit back to stock",
                      rec["outcome"] == "applied"
                      and cur["kind"] == "stock"
                      and cur["local_commits"] == 0
                      and cur["commit"] == r020
                      and "line_4 = 444" in (u1_dev / "widget.py").read_text(encoding="utf-8")
                      and "line_5 = 555" in (u1_dev / "widget.py").read_text(encoding="utf-8"),
                      repr((rec.get("outcome"), cur)))
                # Rollback restores pre-update commit cleanly
                rb = up.rollback(box=FakeBox(), tell=False)
                check("rollback after dissolution restores pre-update commit with local fix",
                      rb["outcome"] == "rolled-back"
                      and git(u1_dev, "rev-parse", "HEAD").stdout.strip() == pre_update_sha,
                      repr(rb.get("outcome")))

            # 11b. Merged contribution L1 PLUS unrelated local commit L2 -> only L2 kept!
            u2_dir = tmp / "upd-mixed"
            u2_dir.mkdir()
            u2_orig, u2_dev = init_release_repo(u2_dir, "0.1.0")
            wlines = (u2_dev / "widget.py").read_text(encoding="utf-8").splitlines()
            wlines[4] = "line_5 = 555"
            (u2_dev / "widget.py").write_text("\n".join(wlines) + "\n", encoding="utf-8")
            git(u2_dev, "add", "widget.py")
            git(u2_dev, "commit", "-qm", "Upstreamed fix", date="2026-01-05T00:00:00Z")
            (u2_dev / "other.py").write_text("value = 'keep-me'\n", encoding="utf-8")
            git(u2_dev, "add", "other.py")
            git(u2_dev, "commit", "-qm", "Private local tweak", date="2026-01-06T00:00:00Z")
            make_release(u2_orig, u2_dir / "rel", "0.2.0", upstream_adjacent)
            with patch.object(lc, "ROOT", u2_dev), patch.object(up, "STATE", u2_dir / "ustate"):
                rec2 = up.apply("0.2.0", box=FakeBox(), tell=False)
                cur2 = up.current()
                lc_list = up.local_commits("0.2.0")
                check("mixed update dissolves L1 and keeps only L2",
                      rec2["outcome"] == "applied"
                      and cur2["kind"] == "development"
                      and cur2["local_commits"] == 1
                      and len(lc_list) == 1 and "Private local tweak" in lc_list[0]
                      and "keep-me" in (u2_dev / "other.py").read_text(encoding="utf-8")
                      and "line_4 = 444" in (u2_dev / "widget.py").read_text(encoding="utf-8")
                      and "line_5 = 555" in (u2_dev / "widget.py").read_text(encoding="utf-8"),
                      repr((rec2.get("outcome"), lc_list)))

            # 11c. Multi-commit tracked PR squashed into one upstream commit -> dissolves & marks dissolved_in
            u3_dir = tmp / "upd-squash"
            u3_dir.mkdir()
            u3_orig, u3_dev = init_release_repo(u3_dir, "0.1.0")
            (u3_dev / "widget.py").write_text(
                (u3_dev / "widget.py").read_text(encoding="utf-8").replace("line_1 = 1", "line_1 = 10"),
                encoding="utf-8",
            )
            git(u3_dev, "add", "widget.py")
            git(u3_dev, "commit", "-qm", "Part A")
            s_a = git(u3_dev, "rev-parse", "HEAD").stdout.strip()
            (u3_dev / "widget.py").write_text(
                (u3_dev / "widget.py").read_text(encoding="utf-8").replace("line_10 = 10", "line_10 = 100"),
                encoding="utf-8",
            )
            git(u3_dev, "add", "widget.py")
            git(u3_dev, "commit", "-qm", "Part B")
            s_b = git(u3_dev, "rev-parse", "HEAD").stdout.strip()
            comb_diff = git(u3_dev, "diff", "refs/tags/0.1.0", s_b).stdout
            comb_pid = prc.patch_id_of_diff(comb_diff, u3_dev)
            with closing(delivery.database()) as db, db:
                db.execute(
                    "INSERT INTO sent(id,repo,number,title,kind,pr_state,source_commits,patch_ids,fixed) "
                    "VALUES (?,?,?,?,?,?,?,?,?)",
                    ("deadbeef99990001", "test/loam", 55, "Squashed PR", "pr", "merged",
                     json.dumps([s_a, s_b]), json.dumps([comb_pid]), "merged"),
                )

            def upstream_squashed(w: Path):
                txt = (w / "widget.py").read_text(encoding="utf-8")
                txt = txt.replace("line_1 = 1", "line_1 = 10").replace("line_10 = 10", "line_10 = 100")
                (w / "widget.py").write_text(txt, encoding="utf-8")
                git(w, "add", "widget.py")
                git(w, "commit", "-qm", "Squashed PR (#55)", who=(NAME_ADA, EMAIL_ADA))

            r3 = make_release(u3_orig, u3_dir / "rel", "0.2.0", upstream_squashed)
            with patch.object(lc, "ROOT", u3_dev), patch.object(up, "STATE", u3_dir / "ustate"):
                rec3 = up.apply("0.2.0", box=FakeBox(), tell=False)
                cur3 = up.current()
            with closing(delivery.database()) as db:
                d_in = db.execute("SELECT dissolved_in FROM sent WHERE id='deadbeef99990001'").fetchone()[0]
            check("squashed multi-commit tracked PR dissolves to stock and marks dissolved_in=0.2.0",
                  rec3["outcome"] == "applied" and cur3["kind"] == "stock"
                  and cur3["commit"] == r3 and d_in == "0.2.0",
                  repr((rec3.get("outcome"), cur3, d_in)))

            # 11d. Declined/closed PR where upstream changed same line DIFFERENTLY -> STILL refuses!
            u4_dir = tmp / "upd-declined"
            u4_dir.mkdir()
            u4_orig, u4_dev = init_release_repo(u4_dir, "0.1.0")
            (u4_dev / "other.py").write_text("value = 'owner-choice'\n", encoding="utf-8")
            git(u4_dev, "add", "other.py")
            git(u4_dev, "commit", "-qm", "Owner preference")
            s_dec = git(u4_dev, "rev-parse", "HEAD").stdout.strip()
            with closing(delivery.database()) as db, db:
                db.execute(
                    "INSERT INTO sent(id,repo,number,title,kind,pr_state,source_commits,fixed) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    ("deadbeef99990002", "test/loam", 56, "Declined PR", "pr", "closed",
                     json.dumps([s_dec]), "closed"),
                )

            def upstream_different(w: Path):
                (w / "other.py").write_text("value = 'upstream-different'\n", encoding="utf-8")
                git(w, "add", "other.py")
                git(w, "commit", "-qm", "Upstream chose different value")

            make_release(u4_orig, u4_dir / "rel", "0.2.0", upstream_different)
            with patch.object(lc, "ROOT", u4_dev), patch.object(up, "STATE", u4_dir / "ustate"):
                rec4 = up.apply("0.2.0", box=FakeBox(), tell=False)
                check("declined PR with different upstream content still refuses with conflict",
                      rec4["outcome"] == "refused"
                      and (rec4.get("refusal") or {}).get("code") == "conflict"
                      and "owner-choice" in (u4_dev / "other.py").read_text(encoding="utf-8"),
                      repr(rec4.get("outcome")))

            # 11e. Multi-release merge history (0.1.0 -> L1 -> merge 0.1.1 -> 0.2.0 carrying rebased L1')
            u5_dir = tmp / "upd-multi"
            u5_dir.mkdir()
            u5_orig, u5_dev = init_release_repo(u5_dir, "0.1.0")
            (u5_dev / "widget.py").write_text(
                (u5_dev / "widget.py").read_text(encoding="utf-8").replace("line_8 = 8", "line_8 = 88"),
                encoding="utf-8",
            )
            git(u5_dev, "add", "widget.py")
            git(u5_dev, "commit", "-qm", "Fix line_8")
            make_release(u5_orig, u5_dir / "rel1", "0.1.1", lambda w: (
                (w / "other.py").write_text("value = 'v011'\n", encoding="utf-8"),
                git(w, "add", "other.py"),
                git(w, "commit", "-qm", "Release 0.1.1 change"),
            ))
            with patch.object(lc, "ROOT", u5_dev), patch.object(up, "STATE", u5_dir / "ustate"):
                r011 = up.apply("0.1.1", box=FakeBox(), tell=False)
                check("intermediate 0.1.1 merges around L1", r011["outcome"] == "applied" and up.current()["local_commits"] == 1)
                r020_m = make_release(u5_orig, u5_dir / "rel2", "0.2.0", lambda w: (
                    (w / "widget.py").write_text(
                        (w / "widget.py").read_text(encoding="utf-8").replace("line_8 = 8", "line_8 = 88"),
                        encoding="utf-8",
                    ),
                    git(w, "add", "widget.py"),
                    git(w, "commit", "-qm", "Fix line_8", who=(NAME_ADA, EMAIL_ADA)),
                ))
                rec5 = up.apply("0.2.0", box=FakeBox(), tell=False)
                cur5 = up.current()
                check("0.2.0 dissolves L1 even across prior 0.1.1 merge commit",
                      rec5["outcome"] == "applied" and cur5["kind"] == "stock"
                      and cur5["local_commits"] == 0 and cur5["commit"] == r020_m,
                      repr((rec5.get("outcome"), cur5)))

            # 11f. Forced dissolve_plan exception -> move_to falls back to plain merge
            u6_dir = tmp / "upd-dissolve-boom"
            u6_dir.mkdir()
            u6_orig, u6_dev = init_release_repo(u6_dir, "0.1.0")
            (u6_dev / "local_only.py").write_text("LOCAL_FEATURE = True\n", encoding="utf-8")
            git(u6_dev, "add", "local_only.py")
            git(u6_dev, "commit", "-qm", "Owner local feature")
            make_release(u6_orig, u6_dir / "rel", "0.2.0", lambda w: (
                (w / "other.py").write_text("value = 'v020-plain-merge'\n", encoding="utf-8"),
                git(w, "add", "other.py"),
                git(w, "commit", "-qm", "Upstream 0.2.0"),
            ))
            boom_calls = []

            def exploding_dissolve_plan(*_a, **_kw):
                boom_calls.append(1)
                raise RuntimeError("simulated damaged reports database")

            with (
                patch.object(lc, "ROOT", u6_dev),
                patch.object(up, "STATE", u6_dir / "ustate"),
                patch.object(prc, "dissolve_plan", side_effect=exploding_dissolve_plan),
            ):
                rec6 = up.apply("0.2.0", box=FakeBox(), tell=False)
                cur6 = up.current()
                move_step = next((s for s in rec6.get("steps", []) if s.get("name") == "move"), {})
                check("update falls back to plain merge when dissolve_plan raises",
                      rec6["outcome"] == "applied"
                      and len(boom_calls) >= 2  # called in both merge_conflicts and move_to
                      and cur6["version"] == "0.2.0"
                      and "merged 0.2.0 into" in str(move_step.get("detail") or "")
                      and (u6_dev / "local_only.py").read_text(encoding="utf-8") == "LOCAL_FEATURE = True\n"
                      and "v020-plain-merge" in (u6_dev / "other.py").read_text(encoding="utf-8"),
                      repr((rec6.get("outcome"), len(boom_calls), move_step, cur6)))

            # ---------------------------------------------------------------
            # 12. CLI smoke check (`bin/loam report pr|preview|card|send|track`)
            # ---------------------------------------------------------------
            cli_env = {**os.environ, "LOAM_CONFIG": str(cfg), "LOAM_AGENT": "wren"}
            cli_pr = subprocess.run(
                [str(AGENTS / "bin" / "loam"), "report", "pr",
                 "--title", "CLI smoke test fix",
                 "--body", "Checks the full CLI path.",
                 "--commits", l2,
                 "--tests", "python3 tests/test_pr_contribution.py -> OK",
                 "--topic", "report:cli-smoke",
                 "--json"],
                env=cli_env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30,
            )
            check("CLI `loam report pr --json` exits 0 and emits frozen draft + card",
                  cli_pr.returncode == 0, cli_pr.stderr)
            cli_data = json.loads(cli_pr.stdout)
            cli_id = cli_data["id"]
            cli_card = subprocess.run(
                [str(AGENTS / "bin" / "loam"), "report", "card", cli_id],
                env=cli_env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30,
            )
            check("CLI `loam report card ID` prints two-line card fence",
                  cli_card.returncode == 0 and cli_card.stdout.strip() == f"```card report={cli_id} topic=report:cli-smoke\n```",
                  cli_card.stdout)
            cli_show = subprocess.run(
                [str(AGENTS / "bin" / "loam"), "report", "preview", cli_id],
                env=cli_env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30,
            )
            check("CLI `loam report preview ID` renders human-readable PR preview",
                  cli_show.returncode == 0 and "Pull request to test/loam" in cli_show.stdout
                  and "line_5 = 500" in cli_show.stdout
                  and "no sign-off or agreement yet" in cli_show.stdout
                  and "sign-off, and contributor agreement" in cli_show.stdout
                  and f"Agreement added when you say yes: {AGREEMENT_ADA}" in prc.show_pr(pr1),
                  cli_show.stdout + cli_show.stderr)
            cli_noyes = subprocess.run(
                [str(AGENTS / "bin" / "loam"), "report", "send", cli_id],
                env=cli_env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30,
            )
            check("CLI `loam report send ID` without --yes exits 2",
                  cli_noyes.returncode == 2 and "--yes" in cli_noyes.stderr, cli_noyes.stderr)
            cli_track = subprocess.run(
                [str(AGENTS / "bin" / "loam"), "report", "track", cli_id, "https://github.com/test/loam/pull/77"],
                env=cli_env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30,
            )
            check("CLI `loam report track ID PR_URL` records pull request #77",
                  cli_track.returncode == 0 and cli_track.stdout.strip() == "https://github.com/test/loam/pull/77",
                  cli_track.stderr)

            # ---------------------------------------------------------------
            # 13. Role text, skill, and guide updates checked
            # ---------------------------------------------------------------
            for rel, needle in [
                ("engineer/install/role.md", "loam report pr"),
                ("engineer/install/project.md", "loam report pr"),
                ("CONTRIBUTING.md", "loam report pr"),
                ("docs/library/skills/loam-filing-a-bug-or-feature/SKILL.md", "loam report pr"),
                ("docs/library/skills/loam-how-it-works/SKILL.md", "loam report pr"),
                ("docs/library/skills/loam-working-with-the-engineer/SKILL.md", "loam report pr"),
                ("docs/library/skills/loam-inline-cards/SKILL.md", "upstream pull requests"),
                ("bin/engineer-job", "loam report pr"),
            ]:
                txt = (AGENTS / rel).read_text(encoding="utf-8")
                check(f"{rel} documents upstream pull requests", needle in txt)

        finally:
            gh.STORE_DIR, gh.STORE_PATH, gh.LOCK_PATH, gh.API, gh.WEB = orig_gh
            prc.REMOTE_BASE, prc.FORK_READY_TRIES, prc.FORK_READY_WAIT_S = orig_prc
            pr_target.API = orig_target_api
            srv.shutdown()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n{'OK' if fails == 0 else 'FAILED'}: {fails} failure(s)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
