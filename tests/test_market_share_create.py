#!/usr/bin/env python3
"""Exercise `loam market share` repository creation, token refresh, and refusals
against a local fake GitHub API + bare git remotes.

Run: python3 tests/run-all test_market_share_create.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import loam_github  # noqa: E402
import loam_github_app as gh  # noqa: E402
import loam_market_asset  # noqa: E402
import loam_marketplace as mk  # noqa: E402
import loam_plugins  # noqa: E402

results: list[bool] = []


def check(label: str, got, want) -> None:
    ok = got == want
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label:72} got={got!r}"[:220])
    if not ok:
        print(f"      wanted {want!r}")


KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = KEY.private_bytes(serialization.Encoding.PEM,
                        serialization.PrivateFormat.TraditionalOpenSSL,
                        serialization.NoEncryption()).decode()
CLIENT_ID = "Iv23liSHARETEST"


def iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


class FakeGitHub:
    hub: Path
    calls: list[tuple[str, str, dict]] = []
    user_login = "octo"
    user_id: int | None = 424242
    user_name: str | None = "Octo Author"
    user_status = 200
    user_token = "ghu_initial"
    org_user_token = "ghu_org_initial"
    org_user_payload: dict | None = None
    refresh_token = "ghr_initial"
    pair = 0
    selection = "all"
    permissions: dict[str, str] = {
        "administration": "write",
        "contents": "write",
        "metadata": "read",
        "workflows": "write",
    }
    repos: dict[str, dict] = {}
    reaches: set[str] = set()
    hidden_existing: set[str] = set()
    force_create_403 = False
    next_id = 9000

    @classmethod
    def reset(cls, hub: Path) -> None:
        cls.hub = hub
        cls.calls = []
        cls.user_login = "octo"
        cls.user_id = 424242
        cls.user_name = "Octo Author"
        cls.user_status = 200
        cls.user_token = "ghu_initial"
        cls.org_user_token = "ghu_org_initial"
        cls.org_user_payload = None
        cls.refresh_token = "ghr_initial"
        cls.pair = 0
        cls.selection = "all"
        cls.permissions = {
            "administration": "write",
            "contents": "write",
            "metadata": "read",
            "workflows": "write",
        }
        cls.repos = {}
        cls.reaches = set()
        cls.hidden_existing = set()
        cls.force_create_403 = False
        cls.next_id = 9000

    @classmethod
    def init_bare(cls, owner: str, name: str) -> Path:
        bare = cls.hub / owner / f"{name}.git"
        bare.parent.mkdir(parents=True, exist_ok=True)
        if not bare.exists():
            subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
        return bare

    @classmethod
    def add_existing(cls, owner: str, name: str, *, private: bool = True,
                     in_installation: bool = True) -> dict:
        cls.next_id += 1
        full = f"{owner}/{name}"
        rec = {
            "id": cls.next_id,
            "name": name,
            "full_name": full,
            "owner": {"login": owner},
            "private": private,
            "visibility": "private" if private else "public",
            "default_branch": "main",
        }
        cls.repos[full.lower()] = rec
        if in_installation:
            cls.reaches.add(name)
        cls.init_bare(owner, name)
        return rec

    @classmethod
    def issue(cls) -> dict:
        cls.pair += 1
        cls.user_token = f"ghu_refreshed_{cls.pair}"
        cls.refresh_token = f"ghr_refreshed_{cls.pair}"
        return {
            "access_token": cls.user_token,
            "expires_in": 28800,
            "refresh_token": cls.refresh_token,
            "refresh_token_expires_in": 15897600,
            "token_type": "bearer",
            "scope": "",
        }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def answer(self, status: int, body: dict | None = None) -> None:
        raw = b"" if body is None else json.dumps(body).encode()
        self.send_response(status)
        if body is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        if raw:
            self.wfile.write(raw)

    def read_body(self) -> dict:
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.headers.get("Content-Type", "").startswith("application/x-www-form"):
            return dict(urllib.parse.parse_qsl(raw.decode()))
        return json.loads(raw) if raw else {}

    def _check_user_auth(self) -> bool:
        return self.headers.get("Authorization") == f"Bearer {FakeGitHub.user_token}"

    def do_GET(self):  # noqa: N802
        FakeGitHub.calls.append(("GET", self.path, {}))
        if self.path == "/user":
            if (FakeGitHub.org_user_payload is not None
                    and self.headers.get("Authorization") == f"Bearer {FakeGitHub.org_user_token}"):
                return self.answer(200, dict(FakeGitHub.org_user_payload))
            if not self._check_user_auth():
                return self.answer(401, {"message": "Bad credentials"})
            if FakeGitHub.user_status != 200:
                return self.answer(FakeGitHub.user_status, {"message": "Upstream error"})
            payload: dict = {"login": FakeGitHub.user_login}
            if FakeGitHub.user_id is not None:
                payload["id"] = FakeGitHub.user_id
            if FakeGitHub.user_name is not None:
                payload["name"] = FakeGitHub.user_name
            return self.answer(200, payload)
        if self.path.startswith("/app/installations/"):
            inst_id = int(self.path.split("/")[3])
            acct = "acme-org" if inst_id == 200 else FakeGitHub.user_login
            perms = ({"contents": "write", "metadata": "read", "pull_requests": "write"}
                     if inst_id == 200 else dict(FakeGitHub.permissions))
            return self.answer(200, {
                "id": inst_id,
                "account": {"login": acct},
                "repository_selection": FakeGitHub.selection,
                "permissions": perms,
            })
        if self.path.startswith("/repos/"):
            parts = self.path.strip("/").split("/")
            if len(parts) == 3:
                full = f"{parts[1]}/{parts[2]}".lower()
                if self.headers.get("Authorization"):
                    if not self._check_user_auth():
                        return self.answer(401, {"message": "Bad credentials"})
                    repo = FakeGitHub.repos.get(full)
                    if not repo:
                        return self.answer(404, {"message": "Not Found"})
                    return self.answer(200, repo)
                # Unauthenticated public check (is_public)
                repo = FakeGitHub.repos.get(full)
                if repo and not repo["private"]:
                    return self.answer(200, repo)
                return self.answer(404, {"message": "Not Found"})
        return self.answer(404, {"message": "Not Found"})

    def do_POST(self):  # noqa: N802
        body = self.read_body()
        FakeGitHub.calls.append(("POST", self.path, body))
        if self.path == "/login/oauth/access_token":
            if body.get("grant_type") == "refresh_token":
                if body.get("refresh_token") != FakeGitHub.refresh_token:
                    return self.answer(200, {"error": "bad_refresh_token"})
                return self.answer(200, FakeGitHub.issue())
            return self.answer(200, {"error": "unsupported_grant_type"})
        if self.path.startswith("/app/installations/") and self.path.endswith("/access_tokens"):
            wanted = set(body.get("repositories") or [])
            if wanted and not (wanted <= FakeGitHub.reaches):
                return self.answer(422, {"message": "Repository is not accessible to the installation."})
            return self.answer(201, {
                "token": "ghs_install_tok",
                "expires_at": iso(time.time() + 3600),
            })
        if self.path == "/user/repos":
            if not self._check_user_auth():
                return self.answer(401, {"message": "Bad credentials"})
            if FakeGitHub.force_create_403:
                return self.answer(403, {"message": "Resource not accessible by integration"})
            name = body["name"]
            full = f"{FakeGitHub.user_login}/{name}".lower()
            if full in FakeGitHub.repos or full in FakeGitHub.hidden_existing:
                return self.answer(422, {
                    "message": "Repository creation failed.",
                    "errors": [{"resource": "Repository", "code": "custom",
                                "field": "name", "message": "name already exists on this account"}],
                })
            private = bool(body.get("private", True))
            rec = FakeGitHub.add_existing(
                FakeGitHub.user_login, name, private=private,
                in_installation=(FakeGitHub.selection == "all"))
            rec["description"] = body.get("description", "")
            return self.answer(201, rec)
        return self.answer(404, {"message": "Not Found"})

    def do_PUT(self):  # noqa: N802
        FakeGitHub.calls.append(("PUT", self.path, {}))
        parts = self.path.strip("/").split("/")
        if parts[:2] == ["user", "installations"] and parts[3:4] == ["repositories"]:
            if not self._check_user_auth():
                return self.answer(401, {"message": "Bad credentials"})
            repo_id = int(parts[4])
            found = next((r for r in FakeGitHub.repos.values() if r["id"] == repo_id), None)
            if not found:
                return self.answer(404, {"message": "Not Found"})
            FakeGitHub.reaches.add(found["name"])
            return self.answer(204, None)
        return self.answer(404, {"message": "Not Found"})


def write_store(*, authorized: bool = True, installed: bool = True,
                expired_hours: float | None = None, last_error: str | None = None,
                selection: str = "all", org_app: str | None = None,
                org_authorized: bool = False) -> None:
    data: dict = {}
    if installed or authorized or last_error:
        data["app"] = {
            "id": 4242, "slug": "loam", "html_url": "https://github.com/apps/loam",
            "owner": FakeGitHub.user_login, "client_id": CLIENT_ID,
            "client_secret": "secret", "pem": PEM,
            "registered_at": iso(time.time() - 86400),
        }
        data["health"] = {"last_ok_at": iso(time.time() - 3600), "last_error": last_error}
    if installed:
        data["installation"] = {
            "installation_id": 99,
            "account": FakeGitHub.user_login,
            "repository_selection": selection,
            "installed_at": iso(time.time() - 86400),
        }
    if authorized:
        exp = time.time() - expired_hours * 3600 if expired_hours is not None else time.time() + 25000
        data["user"] = {
            "login": FakeGitHub.user_login,
            "token": FakeGitHub.user_token,
            "token_expires_at": iso(exp),
            "refresh_token": FakeGitHub.refresh_token,
            "refresh_expires_at": iso(time.time() + 90 * 86400),
            "authorized_at": iso(time.time() - 86400),
        }
    if org_app:
        data["org_apps"] = {
            org_app: {
                "org": org_app,
                "app": {
                    "id": 5151, "slug": f"loam-{org_app}",
                    "html_url": f"https://github.com/apps/loam-{org_app}",
                    "owner": org_app, "client_id": CLIENT_ID,
                    "client_secret": "secret", "pem": PEM,
                    "registered_at": iso(time.time() - 86400),
                },
                "installation": {
                    "installation_id": 200, "account": org_app,
                    "repository_selection": "all", "installed_at": iso(time.time() - 86400),
                },
                "health": {"last_ok_at": iso(time.time() - 3600), "last_error": None},
                **({
                    "user": {
                        "login": (FakeGitHub.org_user_payload or {}).get("login", "ada"),
                        "token": FakeGitHub.org_user_token,
                        "token_expires_at": iso(time.time() + 25000),
                        "refresh_token": "ghr_org",
                        "refresh_expires_at": iso(time.time() + 90 * 86400),
                        "authorized_at": iso(time.time() - 86400),
                    }
                } if org_authorized else {}),
            }
        }
    if data:
        gh.save(data)
    else:
        gh.STORE_PATH.unlink(missing_ok=True)


def run_share_err(pid: str, repo: str, *, public: bool = False) -> str | None:
    try:
        mk.share(pid, repo, public=public)
        return None
    except mk.ShareError as exc:
        return str(exc)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="loam-share-create-"))
    hub = tmp / "hub"
    hub.mkdir()
    FakeGitHub.reset(hub)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    fake_url = f"http://127.0.0.1:{port}"
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    saved = (
        gh.STORE_DIR, gh.STORE_PATH, gh.LOCK_PATH, gh.API, gh.WEB,
        gh.PROVE_WAIT_S, loam_github.API, loam_github.helper_env,
        mk._share_base, loam_market_asset.publish, loam_plugins.yours_root,
    )
    published: list[tuple[str, str, str]] = []
    try:
        os.environ.update({
            "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "t@example.test",
            "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "t@example.test",
            "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
        })
        os.environ.pop("LOAM_SHARE_GIT_BASE", None)

        gh.STORE_DIR = tmp / "github"
        gh.STORE_PATH = gh.STORE_DIR / "integration.json"
        gh.LOCK_PATH = gh.STORE_DIR / "integration.lock"
        gh.API = gh.WEB = fake_url
        gh.PROVE_WAIT_S = 0.01
        loam_github.API = fake_url
        loam_github.helper_env = lambda repo: {"LOAM_TEST_HELPER": repo}
        mk._share_base = lambda: f"file://{hub}/"
        loam_market_asset.publish = lambda repo, tag, pid, *a: (
            published.append((repo, tag, pid)) or f"https://github.com/{repo}/releases/download/{tag}/loam-{pid}.tar"
        )
        plugins_dir = tmp / "plugins"
        loam_plugins.yours_root = lambda: plugins_dir

        pet = plugins_dir / "pocket-pets"
        pet.mkdir(parents=True)
        (pet / "PLUGIN.md").write_text(
            "---\nid: pocket-pets\nname: Pocket Pets\nversion: 1.0.0\napi: 0\n"
            "kind: [extension]\nauthor: Sam\n"
            "description: Tiny companions for your Loam workspace.\n---\nPocket Pets.\n",
            encoding="utf-8",
        )
        (pet / "entry.js").write_text("export default {};\n", encoding="utf-8")

        # 1. Create-when-missing: private by default (all repositories)
        write_store(authorized=True, selection="all")
        out = mk.share("pocket-pets", "octo/loam-pocket-pets")
        create_calls = [b for m, p, b in FakeGitHub.calls if m == "POST" and p == "/user/repos"]
        check("create-when-missing calls POST /user/repos with private=True",
              (len(create_calls), create_calls[0]["name"], create_calls[0]["private"]),
              (1, "loam-pocket-pets", True))
        check("share returns created=True, public=False and install link",
              (out["created"], out["public"], out["link"]),
              (True, False, "https://github.com/octo/loam-pocket-pets/tree/v1.0.0"))
        listed = subprocess.run(
            ["git", "-C", str(hub / "octo" / "loam-pocket-pets.git"),
             "ls-tree", "-r", "--name-only", "v1.0.0"],
            capture_output=True, text=True, check=True).stdout.split()
        check("new repo holds the tagged plugin files at the repository root",
              listed, ["PLUGIN.md", "entry.js"])
        commit_who = subprocess.run(
            ["git", "-C", str(hub / "octo" / "loam-pocket-pets.git"),
             "log", "-1", "--format=%an <%ae> | %cn <%ce>", "v1.0.0"],
            capture_output=True, text=True, check=True).stdout.strip()
        check("shared commit uses connected /user name and <id>+<login>@users.noreply.github.com",
              commit_who,
              "Octo Author <424242+octo@users.noreply.github.com> | "
              "Octo Author <424242+octo@users.noreply.github.com>")
        tagger_who = subprocess.run(
            ["git", "-C", str(hub / "octo" / "loam-pocket-pets.git"),
             "for-each-ref", "--format=%(taggername) %(taggeremail)", "refs/tags/v1.0.0"],
            capture_output=True, text=True, check=True).stdout.strip()
        check("shared annotated tag uses connected /user identity",
              tagger_who, "Octo Author <424242+octo@users.noreply.github.com>")
        check("release asset published for newly created repo",
              published[-1], ("octo/loam-pocket-pets", "v1.0.0", "pocket-pets"))

        # 2. Create-when-missing on selected repositories: adds repo to installation via PUT
        FakeGitHub.calls.clear()
        FakeGitHub.selection = "selected"
        write_store(authorized=True, selection="selected")
        out_sel = mk.share("pocket-pets", "octo/loam-pocket-pets-sel")
        put_calls = [p for m, p, _ in FakeGitHub.calls if m == "PUT" and "/repositories/" in p]
        check("selected-repos install adds newly created repo to installation before cloning",
              (out_sel["created"], out_sel["public"], len(put_calls)),
              (True, False, 1))
        FakeGitHub.selection = "all"

        # 3. Create-when-missing with public=True (explicit owner yes)
        FakeGitHub.calls.clear()
        write_store(authorized=True, selection="all")
        out_pub = mk.share("pocket-pets", "octo/loam-pocket-pets-pub", public=True)
        create_calls = [b for m, p, b in FakeGitHub.calls if m == "POST" and p == "/user/repos"]
        check("create-when-missing with public=True sends private=False",
              (len(create_calls), create_calls[0]["private"], out_pub["created"], out_pub["public"]),
              (1, False, True, True))

        # 4. Existing private repo: does NOT recreate or flip visibility even with public=True
        FakeGitHub.calls.clear()
        out_existing = mk.share("pocket-pets", "octo/loam-pocket-pets", public=True)
        create_calls = [b for m, p, b in FakeGitHub.calls if m == "POST" and p == "/user/repos"]
        check("existing private repo is reused without POST /user/repos or flipping public",
              (len(create_calls), out_existing["created"], out_existing["public"]),
              (0, False, False))

        # 5. Expired 8-hour user token (e.g. expired 12 hours ago) is refreshed BEFORE API calls
        FakeGitHub.calls.clear()
        old_token = FakeGitHub.user_token
        write_store(authorized=True, expired_hours=12.0)
        out_exp = mk.share("pocket-pets", "octo/loam-pocket-pets-late")
        oauth_calls = [b for m, p, b in FakeGitHub.calls if m == "POST" and p == "/login/oauth/access_token"]
        stored_after = gh.load()["user"]["token"]
        check("expired 8-hour user token is refreshed before create and saved to store",
              (len(oauth_calls), oauth_calls[0].get("grant_type"),
               stored_after != old_token, stored_after == FakeGitHub.user_token,
               out_exp["created"]),
              (1, "refresh_token", True, True, True))

        # 6. Stale token with non-expired timestamp gets 401 -> force-refreshes once and succeeds
        FakeGitHub.calls.clear()
        write_store(authorized=True, expired_hours=None)
        # Rotate token on fake server so the stored token triggers HTTP 401
        FakeGitHub.user_token = "ghu_rotated_on_github"
        out_401 = mk.share("pocket-pets", "octo/loam-pocket-pets-401")
        oauth_calls = [b for m, p, b in FakeGitHub.calls if m == "POST" and p == "/login/oauth/access_token"]
        check("401 on stale token triggers force-refresh retry and succeeds",
              (len(oauth_calls), out_401["created"]),
              (1, True))

        # 7. Refusal: old install whose GitHub App lacks administration: write
        FakeGitHub.calls.clear()
        FakeGitHub.permissions = {"contents": "write", "metadata": "read", "workflows": "write"}
        write_store(authorized=True)
        err_perm = run_share_err("pocket-pets", "octo/loam-no-admin")
        check("old install lacking administration: write refuses in plain words pointing to Settings",
              (err_perm is not None,
               "permission to create repositories" in (err_perm or ""),
               "Settings › Connections › GitHub" in (err_perm or ""),
               "github.com" not in (err_perm or "").lower()),
              (True, True, True, True))
        FakeGitHub.permissions = {
            "administration": "write", "contents": "write",
            "metadata": "read", "workflows": "write",
        }

        # 8. Refusal: GitHub answers 403 on POST /user/repos
        FakeGitHub.force_create_403 = True
        write_store(authorized=True)
        err_403 = run_share_err("pocket-pets", "octo/loam-403")
        check("403 on POST /user/repos refuses pointing to Settings, not github.com",
              (err_403 is not None,
               "Settings › Connections › GitHub" in (err_403 or ""),
               "github.com" not in (err_403 or "").lower()),
              (True, True, True))
        FakeGitHub.force_create_403 = False

        # 9. Refusal: GitHub not connected (unregistered)
        write_store(authorized=False, installed=False)
        err_unreg = run_share_err("pocket-pets", "octo/loam-unreg")
        check("not connected refuses pointing to Settings › Connections › GitHub",
              (err_unreg is not None,
               "not connected" in (err_unreg or ""),
               "Settings › Connections › GitHub" in (err_unreg or ""),
               "github.com" not in (err_unreg or "").lower()),
              (True, True, True, True))

        # 10. Refusal: installed without user sign-in refuses both missing and existing repos
        write_store(authorized=False, installed=True)
        err_nouser = run_share_err("pocket-pets", "octo/loam-nouser-missing")
        check("installed without user sign-in refuses missing repo pointing to Settings",
              (err_nouser is not None,
               "Finish connecting" in (err_nouser or ""),
               "Settings › Connections › GitHub" in (err_nouser or "")),
              (True, True, True))
        err_nouser_existing = run_share_err("pocket-pets", "octo/loam-pocket-pets")
        check("installed without user sign-in refuses existing repo rather than using fallback identity",
              (err_nouser_existing is not None,
               "commit identity" in (err_nouser_existing or ""),
               "Finish connecting" in (err_nouser_existing or ""),
               "Settings › Connections › GitHub" in (err_nouser_existing or ""),
               "github.com" not in (err_nouser_existing or "").lower()),
              (True, True, True, True, True))

        # 10b. Refusal: /user missing numeric id or returning error never creates repo or pushes
        FakeGitHub.calls.clear()
        FakeGitHub.user_id = None
        write_store(authorized=True)
        err_no_id_new = run_share_err("pocket-pets", "octo/loam-noid-new")
        check("missing /user id refuses before creating a new repository",
              (err_no_id_new is not None,
               "commit identity" in (err_no_id_new or ""),
               [p for m, p, _ in FakeGitHub.calls if m == "POST" and p == "/user/repos"]),
              (True, True, []))
        err_no_id_existing = run_share_err("pocket-pets", "octo/loam-pocket-pets")
        check("missing /user id refuses on existing repo",
              err_no_id_existing is not None and "commit identity" in err_no_id_existing, True)
        FakeGitHub.user_id = 424242

        FakeGitHub.user_status = 500
        err_user_500 = run_share_err("pocket-pets", "octo/loam-pocket-pets")
        check("failing /user (500) refuses with Settings guidance and no fallback",
              (err_user_500 is not None,
               "Settings › Connections › GitHub" in (err_user_500 or "")),
              (True, True))
        FakeGitHub.user_status = 200

        # 10c. Empty profile name on /user falls back to login (still real <id>+<login>@noreply)
        FakeGitHub.user_name = ""
        write_store(authorized=True)
        mk.share("pocket-pets", "octo/loam-blank-name")
        blank_who = subprocess.run(
            ["git", "-C", str(hub / "octo" / "loam-blank-name.git"),
             "log", "-1", "--format=%an <%ae>", "v1.0.0"],
            capture_output=True, text=True, check=True).stdout.strip()
        check("blank /user profile name uses login with real numeric noreply",
              blank_who, "octo <424242+octo@users.noreply.github.com>")
        FakeGitHub.user_name = "Octo Author"

        # 11. Refusal: unhealthy connection
        write_store(authorized=True, last_error="token refresh failed")
        err_unhealthy = run_share_err("pocket-pets", "octo/loam-unhealthy")
        check("unhealthy connection refuses pointing to Settings › Connections › GitHub",
              (err_unhealthy is not None,
               "needs attention" in (err_unhealthy or ""),
               "Settings › Connections › GitHub" in (err_unhealthy or "")),
              (True, True, True))

        # 12. Refusal: wrong owner account (not connected)
        write_store(authorized=True)
        err_wrong = run_share_err("pocket-pets", "someone-else/loam-pet")
        check("wrong owner names connected account and points to Settings",
              (err_wrong is not None,
               "octo" in (err_wrong or ""),
               "Settings › Connections › GitHub" in (err_wrong or "")),
              (True, True, True))

        # 13. Refusal: private repo exists on GitHub but outside selected repositories (422)
        FakeGitHub.hidden_existing.add("octo/loam-hidden")
        write_store(authorized=True, selection="selected")
        err_hidden = run_share_err("pocket-pets", "octo/loam-hidden")
        check("existing hidden private repo (422) points to Settings Connection details",
              (err_hidden is not None,
               "already exists" in (err_hidden or ""),
               "Connection details" in (err_hidden or ""),
               "Settings › Connections › GitHub" in (err_hidden or "")),
              (True, True, True, True))

        # 14. Refusal: org app cannot create missing repo, but can share to existing repo
        write_store(authorized=True, org_app="acme-org")
        err_org = run_share_err("pocket-pets", "acme-org/loam-org-missing")
        check("org app refuses missing repo pointing to Settings",
              (err_org is not None,
               "cannot create repositories" in (err_org or ""),
               "Settings › Connections › GitHub" in (err_org or "")),
              (True, True, True))
        FakeGitHub.add_existing("acme-org", "loam-org-existing", private=True, in_installation=True)
        out_org_ok = mk.share("pocket-pets", "acme-org/loam-org-existing")
        org_who = subprocess.run(
            ["git", "-C", str(hub / "acme-org" / "loam-org-existing.git"),
             "log", "-1", "--format=%an <%ae> | %cn <%ce>", "v1.0.0"],
            capture_output=True, text=True, check=True).stdout.strip()
        check("org app without own user auth commits with personal connected /user identity",
              (out_org_ok["created"], org_who),
              (False,
               "Octo Author <424242+octo@users.noreply.github.com> | "
               "Octo Author <424242+octo@users.noreply.github.com>"))

        FakeGitHub.org_user_payload = {"id": 1815, "login": "ada", "name": "Ada Lovelace"}
        write_store(authorized=True, org_app="acme-org", org_authorized=True)
        FakeGitHub.add_existing("acme-org", "loam-org-own-user", private=True, in_installation=True)
        mk.share("pocket-pets", "acme-org/loam-org-own-user")
        org_own_who = subprocess.run(
            ["git", "-C", str(hub / "acme-org" / "loam-org-own-user.git"),
             "log", "-1", "--format=%an <%ae>", "v1.0.0"],
            capture_output=True, text=True, check=True).stdout.strip()
        check("org app with its own user token commits as that token's /user",
              org_own_who, "Ada Lovelace <1815+ada@users.noreply.github.com>")
        FakeGitHub.org_user_payload = None

        write_store(authorized=False, installed=True, org_app="acme-org", org_authorized=False)
        err_org_nouser = run_share_err("pocket-pets", "acme-org/loam-org-existing")
        check("org app with no user sign-in anywhere refuses cleanly",
              err_org_nouser is not None and "Finish connecting" in err_org_nouser, True)

        # 14b. Tool names, attribution trailers and job ids in commit message or tag are refused
        write_store(authorized=True, selection="all")
        for slug, pname, ver, want_phrase in (
            ("bad-loam", "Loam Helper", "1.0.0", '"Loam"'),
            ("bad-claude", "Claude Notes", "1.0.0", '"Claude"'),
            ("bad-codex", "Codex Runner", "1.0.0", '"Codex"'),
            ("bad-job", "Notes 20260101-120000-deadbeef", "1.0.0", "job id"),
            ("bad-tag", "Clean Notes", "1.0.0-claude.1", '"claude"'),
        ):
            pdir = plugins_dir / slug
            pdir.mkdir(parents=True)
            (pdir / "PLUGIN.md").write_text(
                f"---\nid: {slug}\nname: {pname}\nversion: {ver}\napi: 0\n"
                f"kind: [extension]\nauthor: Sam\ndescription: Test plugin.\n---\nBody.\n",
                encoding="utf-8",
            )
            (pdir / "entry.js").write_text("export default {};\n", encoding="utf-8")
            FakeGitHub.calls.clear()
            err_bad = run_share_err(slug, f"octo/loam-{slug}")
            check(f"share refuses forbidden text {want_phrase} in commit/tag",
                  (err_bad is not None, want_phrase in (err_bad or ""), FakeGitHub.calls),
                  (True, True, []))

        # 14c. Pre-push verifier rejects mismatched author/committer, tagger, or trailer
        bad_bare = FakeGitHub.init_bare("octo", "verify-check")
        bad_work = tmp / "verify-work"
        subprocess.run(["git", "clone", "-q", f"file://{bad_bare}", str(bad_work)], check=True)
        subprocess.run(["git", "-C", str(bad_work), "checkout", "-q", "-b", "main"], check=True)
        (bad_work / "f.txt").write_text("x\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(bad_work), "add", "f.txt"], check=True)
        wrong_env = {**os.environ, "GIT_AUTHOR_NAME": "Stranger", "GIT_AUTHOR_EMAIL": "s@example.test",
                     "GIT_COMMITTER_NAME": "Stranger", "GIT_COMMITTER_EMAIL": "s@example.test"}
        subprocess.run(["git", "-C", str(bad_work), "commit", "-q", "-m",
                        "Clean 1.0.0\n\nCo-authored-by: Bot <bot@example.test>"],
                       env=wrong_env, check=True)
        subprocess.run(["git", "-C", str(bad_work), "tag", "-a", "v1.0.0", "-m", "Clean 1.0.0"],
                       env=wrong_env, check=True)
        try:
            mk._verify_share_push(
                bad_work, "v1.0.0",
                {"name": "Octo Author", "email": "424242+octo@users.noreply.github.com"},
                wrong_env,
            )
            check("_verify_share_push refuses wrong author/committer/tagger and trailer", False, True)
        except mk.ShareError as exc:
            msg = str(exc)
            check("_verify_share_push refuses wrong author/committer/tagger and trailer",
                  ("author is Stranger" in msg, "committer is Stranger" in msg,
                   "tagger is Stranger" in msg, "Co-authored-by trailer" in msg),
                  (True, True, True, True))

        # 15. CLI end-to-end checks via bin/loam-market
        import contextlib
        import importlib.machinery
        import importlib.util
        import io
        loader = importlib.machinery.SourceFileLoader("loam_market_cli", str(ROOT / "bin" / "loam-market"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        cli_mod = importlib.util.module_from_spec(spec)
        loader.exec_module(cli_mod)

        def run_cli(argv: list[str]) -> tuple[int, str, str]:
            out_buf, err_buf = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                rc = cli_mod.main(argv)
            return rc, out_buf.getvalue(), err_buf.getvalue()

        write_store(authorized=True, selection="all")
        rc, out_s, err_s = run_cli(["share", "pocket-pets", "octo/loam-cli-priv"])
        check("CLI share creates private repo by default and prints visibility notice",
              (rc, "Created private repository octo/loam-cli-priv." in out_s,
               "repository is private" in out_s, err_s),
              (0, True, True, ""))

        rc, out_s, err_s = run_cli(["share", "pocket-pets", "octo/loam-cli-pub", "--public"])
        check("CLI share --public creates public repo with no private notice",
              (rc, "Created public repository octo/loam-cli-pub." in out_s,
               "repository is private" not in out_s, err_s),
              (0, True, True, ""))

        rc, out_s, err_s = run_cli(["share", "pocket-pets", "octo/loam-cli-priv", "--public"])
        check("CLI share --public on existing private repo explains visibility was not changed",
              (rc, "already existed as private" in out_s, err_s),
              (0, True, ""))

        rc, out_s, err_s = run_cli(["share", "pocket-pets", "octo/loam-cli-json", "--public", "--json"])
        parsed = json.loads(out_s)
        check("CLI share --public --json reports created=True and public=True",
              (rc, parsed["created"], parsed["public"], err_s),
              (0, True, True, ""))

        FakeGitHub.permissions = {"contents": "write", "metadata": "read", "workflows": "write"}
        rc, out_s, err_s = run_cli(["share", "pocket-pets", "octo/loam-cli-refused"])
        check("CLI share refusal exits 2 with Settings guidance on stderr",
              (rc, "Settings › Connections › GitHub" in err_s, "github.com" not in err_s.lower()),
              (2, True, True))
        FakeGitHub.permissions = {
            "administration": "write", "contents": "write",
            "metadata": "read", "workflows": "write",
        }

        cli_help = subprocess.run(
            [sys.executable, str(ROOT / "bin" / "loam-market"), "share", "--help"],
            capture_output=True, text=True, check=True).stdout
        check("bin/loam-market share --help includes --public",
              "--public" in cli_help, True)

        # 16. Shared skill check: owner manual github.com repo creation step is gone
        skill = (ROOT / "docs" / "library" / "skills"
                 / "loam-publishing-to-the-marketplace" / "SKILL.md").read_text(encoding="utf-8")
        check("skill removes manual 'The owner makes the repository' step and documents --public",
              ("The owner makes the repository" not in skill,
               "--public" in skill,
               "Settings › Connections › GitHub" in skill,
               "private by default" in skill),
              (True, True, True, True))

    finally:
        srv.shutdown()
        srv.server_close()
        (
            gh.STORE_DIR, gh.STORE_PATH, gh.LOCK_PATH, gh.API, gh.WEB,
            gh.PROVE_WAIT_S, loam_github.API, loam_github.helper_env,
            mk._share_base, loam_market_asset.publish, loam_plugins.yours_root,
        ) = saved
        shutil.rmtree(tmp, ignore_errors=True)

    _test_market_asset_publish_uses_user_token()

    failed = results.count(False)
    print(f"\n{'OK' if not failed else 'FAILED'}: {failed} failure(s)")
    return 1 if failed else 0


def _test_market_asset_publish_uses_user_token() -> None:
    """loam_market_asset.publish uses the routed connection's user token (never
    the installation token / broker token route), handles org apps and added
    installations, refreshes once on 401 without duplicating a draft release,
    and refuses when no user authorization exists."""
    import hashlib
    import urllib.parse

    src_text = (ROOT / "lib" / "loam_market_asset.py").read_text(encoding="utf-8")
    check("loam_market_asset.py never asks the broker for an installation token",
          "ask_broker" not in src_text and "installation_token" not in src_text, True)

    tmp = Path(tempfile.mkdtemp(prefix="loam-asset-pub-"))
    repo = tmp / "repo"
    repo.mkdir()
    for cmd in (
        ["init", "-q", "-b", "main"],
        ["config", "user.name", "Octo"],
        ["config", "user.email", "424242+octo@users.noreply.github.com"],
    ):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True)
    (repo / "PLUGIN.md").write_text(
        "---\nid: sample\nname: Sample\nversion: 1.0.0\napi: 0\nkind: [extension]\n---\nHi.\n",
        encoding="utf-8",
    )
    (repo / "README.md").write_text("# Sample\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "Sample 1.0.0"], check=True)
    commit = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()

    state = {
        "valid_tokens": {"ghu_personal_1", "ghu_org_1"},
        "next_id": 100,
        "releases": {},
        "calls": [],
        "fail_upload_once_for": None,
        "refresh_count": 0,
    }

    class ReleaseHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, code, payload):
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _auth_tok(self):
            hdr = self.headers.get("Authorization") or ""
            return hdr.removeprefix("Bearer ").strip()

        def do_GET(self):
            tok = self._auth_tok()
            state["calls"].append(("GET", self.path, tok))
            if tok not in state["valid_tokens"]:
                return self._send(401, {"message": "Bad credentials"})
            parts = self.path.split("/")
            # /repos/<owner>/<repo>/releases/tags/<tag>
            if len(parts) == 7 and parts[4] == "releases" and parts[5] == "tags":
                key = (f"{parts[2]}/{parts[3]}", urllib.parse.unquote(parts[6]))
                rel = state["releases"].get(key)
                if rel and not rel["draft"]:
                    return self._send(200, rel)
                return self._send(404, {"message": "Not Found"})
            return self._send(404, {"message": "unexpected GET"})

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or "0")
            raw = self.rfile.read(length) if length else b""
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path == "/login/oauth/access_token":
                form = urllib.parse.parse_qs(raw.decode("utf-8"))
                rt = (form.get("refresh_token") or [""])[0]
                state["refresh_count"] += 1
                new_tok = f"ghu_refreshed_{rt}_{state['refresh_count']}"
                state["valid_tokens"].add(new_tok)
                state["calls"].append(("POST", parsed.path, rt))
                return self._send(200, {
                    "access_token": new_tok,
                    "expires_in": 28800,
                    "refresh_token": f"{rt}_next",
                    "refresh_token_expires_in": 15897600,
                })
            tok = self._auth_tok()
            state["calls"].append(("POST", parsed.path, tok))
            parts = parsed.path.split("/")
            # /repos/<owner>/<repo>/releases/<id>/assets?name=...
            if len(parts) == 7 and parts[4] == "releases" and parts[6] == "assets":
                if state["fail_upload_once_for"] == tok:
                    state["fail_upload_once_for"] = None
                    state["valid_tokens"].discard(tok)
                    return self._send(401, {"message": "Expired during upload"})
                if tok not in state["valid_tokens"]:
                    return self._send(401, {"message": "Bad credentials"})
                rid = int(parts[5])
                qs = urllib.parse.parse_qs(parsed.query)
                aname = (qs.get("name") or [""])[0]
                digest = "sha256:" + hashlib.sha256(raw).hexdigest()
                asset_obj = {
                    "id": rid * 10 + 1,
                    "name": aname,
                    "state": "uploaded",
                    "size": len(raw),
                    "digest": digest,
                    "browser_download_url": f"https://github.com/{parts[2]}/{parts[3]}/releases/download/tag/{aname}",
                }
                for rel in state["releases"].values():
                    if rel["id"] == rid:
                        rel["assets"].append(asset_obj)
                        return self._send(201, asset_obj)
                return self._send(404, {"message": "release missing"})
            if tok not in state["valid_tokens"]:
                return self._send(401, {"message": "Bad credentials"})
            if len(parts) == 5 and parts[4] == "releases":
                body = json.loads(raw.decode("utf-8"))
                state["next_id"] += 1
                rid = state["next_id"]
                rel = {
                    "id": rid,
                    "tag_name": body["tag_name"],
                    "name": body["name"],
                    "draft": bool(body.get("draft")),
                    "assets": [],
                }
                state["releases"][(f"{parts[2]}/{parts[3]}", body["tag_name"])] = rel
                return self._send(201, rel)
            return self._send(404, {"message": "unexpected POST"})

        def do_PATCH(self):
            tok = self._auth_tok()
            length = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            state["calls"].append(("PATCH", self.path, tok))
            if tok not in state["valid_tokens"]:
                return self._send(401, {"message": "Bad credentials"})
            rid = int(self.path.rsplit("/", 1)[-1])
            for rel in state["releases"].values():
                if rel["id"] == rid:
                    rel["draft"] = bool(body.get("draft", rel["draft"]))
                    return self._send(200, rel)
            return self._send(404, {"message": "release missing"})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), ReleaseHandler)
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    saved = (gh.STORE_DIR, gh.STORE_PATH, gh.LOCK_PATH, gh.API, gh.WEB,
             loam_market_asset.UPLOADS, gh.installation_token, loam_github.ask_broker)
    try:
        gh.STORE_DIR = tmp / "gh"
        gh.STORE_PATH = gh.STORE_DIR / "integration.json"
        gh.LOCK_PATH = gh.STORE_DIR / "integration.lock"
        gh.API = base
        gh.WEB = base
        loam_market_asset.UPLOADS = base

        def forbid(*a, **kw):
            raise AssertionError(f"installation token must not be used: {a} {kw}")

        gh.installation_token = forbid
        loam_github.ask_broker = forbid

        def write_integration(*, personal_tok="ghu_personal_1", personal_rt="rt_p",
                              org_tok="ghu_org_1", org_rt="rt_o", added_org=None):
            data = {
                "app": {"id": 1, "slug": "test-app", "client_id": "cid_p",
                        "client_secret": "sec_p", "pem": "unused"},
                "installation": {"installation_id": 11, "account": "octo"},
                "org_apps": {
                    "acme-org": {
                        "org": "acme-org",
                        "app": {"id": 2, "slug": "org-app", "client_id": "cid_o",
                                "client_secret": "sec_o", "pem": "unused"},
                        "installation": {"installation_id": 22, "account": "acme-org"},
                    }
                },
            }
            if added_org:
                data["added_installations"] = [{"installation_id": 33, "account": added_org}]
            if personal_tok:
                data["user"] = {
                    "login": "octo", "token": personal_tok,
                    "token_expires_at": "2099-01-01T00:00:00Z",
                    "refresh_token": personal_rt,
                    "refresh_expires_at": "2099-01-01T00:00:00Z",
                }
            if org_tok:
                data["org_apps"]["acme-org"]["user"] = {
                    "login": "octo", "token": org_tok,
                    "token_expires_at": "2099-01-01T00:00:00Z",
                    "refresh_token": org_rt,
                    "refresh_expires_at": "2099-01-01T00:00:00Z",
                }
            gh.save(data)

        # 1. Personal repository uses personal user token for API + upload.
        write_integration(added_org="shared-org")
        state["calls"].clear()
        w1 = tmp / "w1"
        w1.mkdir()
        url = loam_market_asset.publish("octo/loam-sample", "v1.0.0", "sample", repo, commit, w1)
        tokens_used = {tok for _, _, tok in state["calls"]}
        check("publish personal repo uses personal user token for all release + upload calls",
              (url.endswith("/loam-sample.tar"), tokens_used,
               state["releases"][("octo/loam-sample", "v1.0.0")]["draft"]),
              (True, {"ghu_personal_1"}, False))

        # 2. Organization with its own GitHub App uses that org app's user token.
        state["calls"].clear()
        w2 = tmp / "w2"
        w2.mkdir()
        loam_market_asset.publish("acme-org/loam-sample", "v1.0.0", "sample", repo, commit, w2)
        check("publish org-app repo uses org app user token, not personal or installation token",
              {tok for _, _, tok in state["calls"]}, {"ghu_org_1"})

        # 3. Organization added as installation of personal app uses personal user token.
        state["calls"].clear()
        w3 = tmp / "w3"
        w3.mkdir()
        loam_market_asset.publish("shared-org/loam-sample", "v1.0.0", "sample", repo, commit, w3)
        check("publish added-installation org repo uses personal user token",
              {tok for _, _, tok in state["calls"]}, {"ghu_personal_1"})

        # 4. 401 on GET refreshes user token once and succeeds.
        write_integration(personal_tok="ghu_stale_get", personal_rt="rt_get")
        state["calls"].clear()
        w4 = tmp / "w4"
        w4.mkdir()
        loam_market_asset.publish("octo/loam-sample", "v1.0.1", "sample", repo, commit, w4)
        oauth_calls = [c for c in state["calls"] if c[1] == "/login/oauth/access_token"]
        check("publish refreshes user token once on 401 GET",
              (len(oauth_calls), state["releases"][("octo/loam-sample", "v1.0.1")]["draft"]),
              (1, False))

        # 5. 401 during upload refreshes user token once and reuses the same draft release id.
        state["valid_tokens"].add("ghu_expire_upload")
        state["fail_upload_once_for"] = "ghu_expire_upload"
        write_integration(personal_tok="ghu_expire_upload", personal_rt="rt_up")
        state["calls"].clear()
        w5 = tmp / "w5"
        w5.mkdir()
        loam_market_asset.publish("octo/loam-sample", "v1.0.2", "sample", repo, commit, w5)
        post_releases = [c for c in state["calls"] if c[0] == "POST" and c[1].endswith("/releases")]
        check("publish refreshes on upload 401 without duplicating draft release",
              (len(post_releases), state["releases"][("octo/loam-sample", "v1.0.2")]["draft"]),
              (1, False))

        # 6. Refuses without user authorization (both personal and org app).
        write_integration(personal_tok=None, org_tok=None)
        for target_repo in ("octo/loam-sample", "acme-org/loam-sample"):
            w6 = tmp / f"w6-{target_repo.split('/')[0]}"
            w6.mkdir()
            got_err = None
            try:
                loam_market_asset.publish(target_repo, "v1.0.3", "sample", repo, commit, w6)
            except gh.IntegrationError as exc:
                got_err = (exc.status, str(exc))
            check(f"publish refuses {target_repo} when no user token is stored",
                  got_err[0] if got_err else None, 409)
    finally:
        srv.shutdown()
        srv.server_close()
        (gh.STORE_DIR, gh.STORE_PATH, gh.LOCK_PATH, gh.API, gh.WEB,
         loam_market_asset.UPLOADS, gh.installation_token, loam_github.ask_broker) = saved
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
