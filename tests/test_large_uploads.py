#!/usr/bin/env python3
"""Tests for resumable large file uploads, Large files root, disk protection,
archive safety, attach-from-file, storage survey, and autocommit guards.

Run: python3 tests/run-all test_large_uploads.py
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AGENTS / "lib"))

import loam_broker as cfg  # noqa: E402
import loam_config as lc  # noqa: E402
import loam_files as files_api  # noqa: E402
import loam_storage as storage_api  # noqa: E402
import loam_threads as threads_rec  # noqa: E402
import loam_uploads as uploads_api  # noqa: E402

loader = importlib.machinery.SourceFileLoader(
    "session_broker", str(AGENTS / "bin" / "session-broker"))
spec = importlib.util.spec_from_loader(loader.name, loader)
broker_mod = importlib.util.module_from_spec(spec)
loader.exec_module(broker_mod)

failures = 0


def check(label: str, got, want) -> None:
    global failures
    if got == want:
        print(f"PASS  {label}")
    else:
        failures += 1
        print(f"FAIL  {label}\n      got={got!r}\n      want={want!r}")


def make_zip_bytes(payload_size: int, member_name: str = "conversations.json",
                   body: bytes | None = None) -> bytes:
    """Build a valid ZIP archive of approximately ``payload_size`` bytes using
    ZIP_STORED so large archives build in milliseconds."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        data = body if body is not None else (b"A" * max(0, payload_size))
        zf.writestr(member_name, data)
    return buf.getvalue()


class Client:
    """Minimal raw HTTP/1.1 client against an ephemeral broker port."""

    def __init__(self, port: int, token: str) -> None:
        self.port = port
        self.token = token

    async def raw(self, method: str, path: str, body: bytes = b"",
                  headers: dict[str, str] | None = None,
                  auth: bool = True, truncate_at: int | None = None) -> tuple[int, dict[str, str], bytes]:
        r, w = await asyncio.open_connection("127.0.0.1", self.port)
        try:
            hdrs = {"Host": "127.0.0.1"}
            if auth:
                hdrs["Authorization"] = f"Bearer {self.token}"
            if headers:
                hdrs.update(headers)
            if "Content-Length" not in hdrs and (body or method in ("POST", "PUT", "PATCH")):
                hdrs["Content-Length"] = str(len(body))
            req = f"{method} {path} HTTP/1.1\r\n" + "".join(
                f"{k}: {v}\r\n" for k, v in hdrs.items()
            ) + "\r\n"
            w.write(req.encode())
            if truncate_at is not None:
                w.write(body[:truncate_at])
                await w.drain()
                w.close()
                try:
                    await w.wait_closed()
                except OSError:
                    pass
                return 0, {}, b""
            if body:
                w.write(body)
            await w.drain()
            status_line = await r.readline()
            if not status_line:
                return 0, {}, b""
            status = int(status_line.decode().split()[1])
            resp_hdrs: dict[str, str] = {}
            while True:
                line = await r.readline()
                if line in (b"\r\n", b"\n", b""):
                    break
                k, _, v = line.decode("utf-8", "replace").partition(":")
                resp_hdrs[k.strip().lower()] = v.strip()
            cl = resp_hdrs.get("content-length")
            if cl is not None and cl.isdigit():
                resp_body = await r.readexactly(int(cl))
            else:
                resp_body = await r.read()
            return status, resp_hdrs, resp_body
        finally:
            try:
                w.close()
                await w.wait_closed()
            except OSError:
                pass

    async def json(self, method: str, path: str, payload: dict | None = None,
                   auth: bool = True) -> tuple[int, dict]:
        body = json.dumps(payload).encode() if payload is not None else b""
        hdrs = {"Content-Type": "application/json"} if payload is not None else {}
        status, _, raw = await self.raw(method, path, body, hdrs, auth=auth)
        try:
            data = json.loads(raw.decode()) if raw else {}
        except json.JSONDecodeError:
            data = {"raw": raw.decode("utf-8", "replace")}
        return status, data


async def run_suite() -> None:
    with tempfile.TemporaryDirectory(prefix="loam-large-uploads-") as td:
        root = Path(td)
        vault = root / "vault"
        large = root / "large-files"
        spaces = root / "ai-labs"
        stage = root / "uploads-stage"
        vault.mkdir()
        (vault / "Notes").mkdir()
        (vault / "15_CONVERSATIONS").mkdir()
        (vault / "98_ATTACHMENTS").mkdir()
        spaces.mkdir()

        orig_vault = cfg.VAULT
        orig_att = cfg.ATTACHMENT_ROOT
        orig_large = cfg.LARGE_FILES_ROOT
        orig_ai = cfg.AI_LABS
        orig_thr = cfg.LARGE_FILE_THRESHOLD
        orig_chunk = cfg.RESUMABLE_UPLOAD_CHUNK_BYTES
        orig_env_dir = os.environ.get("LOAM_UPLOADS_DIR")
        orig_env_res = os.environ.get("LOAM_UPLOAD_DISK_RESERVE_BYTES")

        cfg.VAULT = vault
        cfg.ATTACHMENT_ROOT = vault / "98_ATTACHMENTS"
        cfg.LARGE_FILES_ROOT = large
        cfg.AI_LABS = spaces
        cfg.LARGE_FILE_THRESHOLD = 2 * 1024 * 1024   # 2 MiB for fast threshold tests
        cfg.RESUMABLE_UPLOAD_CHUNK_BYTES = 512 * 1024
        os.environ["LOAM_UPLOADS_DIR"] = str(stage)
        os.environ.pop("LOAM_UPLOAD_DISK_RESERVE_BYTES", None)

        broker = broker_mod.Broker()
        broker.token = "test-token-123"
        server_obj = broker_mod.Server(broker)
        srv = await asyncio.start_server(server_obj._handle, "127.0.0.1", 0)
        port = srv.sockets[0].getsockname()[1]
        c = Client(port, "test-token-123")

        try:
            # 1. GET /v1/limits advertises resumable fields
            st, lim = await c.json("GET", "/v1/limits")
            check("GET /v1/limits succeeds", st, 200)
            check("limits includes resumable_upload_max_bytes (10 GiB)",
                  lim.get("resumable_upload_max_bytes"), cfg.RESUMABLE_UPLOAD_MAX_BYTES)
            check("limits includes resumable_upload_chunk_bytes",
                  lim.get("resumable_upload_chunk_bytes"), cfg.RESUMABLE_UPLOAD_CHUNK_BYTES)
            check("limits includes large_file_threshold_bytes",
                  lim.get("large_file_threshold_bytes"), cfg.LARGE_FILE_THRESHOLD)
            check("limits includes positive resumable_upload_available_bytes",
                  isinstance(lim.get("resumable_upload_available_bytes"), int)
                  and lim["resumable_upload_available_bytes"] > 0, True)
            check("limits includes zip/tgz in attachment_extensions",
                  "zip" in lim.get("attachment_extensions", [])
                  and "tgz" in lim.get("attachment_extensions", []), True)

            # 2. Auth enforcement
            st, _ = await c.json("POST", "/v1/uploads", {
                "target": "attachment", "filename": "x.zip", "size": 100
            }, auth=False)
            check("POST /v1/uploads without bearer token -> 401", st, 401)
            st, _, _ = await c.raw("PATCH", "/v1/uploads/" + "a" * 32, b"hi",
                                   {"Upload-Offset": "0"}, auth=False)
            check("PATCH /v1/uploads/<id> without bearer token -> 401", st, 401)

            # 3. Large root stays hidden on Files home while empty
            st, roots_body = await c.json("GET", "/v1/files/roots")
            check("GET /v1/files/roots while large is empty hides 'large'",
                  [r["root"] for r in roots_body["roots"]], ["vault", "spaces", "system"])
            st, empty_list = await c.json("GET", "/v1/files/list?root=large")
            check("GET /v1/files/list?root=large works even before dir exists",
                  (st, empty_list["entries"]), (200, []))

            # 4. Large thread attachment (> threshold): interrupted mid-chunk,
            #    fingerprint-resumed, 409 offset synced, completed with matching SHA-256!
            #    Include a malicious path traversal entry inside the ZIP to prove
            #    the archive is NEVER unpacked or extracted.
            big_zip = make_zip_bytes(
                3 * 1024 * 1024,
                member_name="../../evil-never-extracted.sh",
                body=b"#!/bin/sh\necho pwned\n" + os.urandom(3 * 1024 * 1024),
            )
            big_sha = hashlib.sha256(big_zip).hexdigest()
            fp = "attachment|t-1|chatgpt-export.zip|" + str(len(big_zip))

            st, sess = await c.json("POST", "/v1/uploads", {
                "target": "attachment",
                "filename": "chatgpt-export.zip",
                "size": len(big_zip),
                "thread_id": "t-1",
                "fingerprint": fp,
            })
            check("POST /v1/uploads creates session (201) targeting 'large'",
                  (st, sess["dest_root"], sess["large"], sess["offset"]),
                  (201, "large", True, 0))
            uid = sess["id"]
            chunk_sz = sess["chunk_bytes"]

            # Send chunks 0 and 1
            for idx in range(2):
                off = idx * chunk_sz
                piece = big_zip[off:off + chunk_sz]
                st, _, raw = await c.raw(
                    "PATCH", f"/v1/uploads/{uid}", piece,
                    {"Upload-Offset": str(off), "Content-Type": "application/octet-stream"},
                )
                ans = json.loads(raw)
                check(f"chunk {idx} accepted (200) and advances offset",
                      (st, ans["offset"], ans["status"]),
                      (200, off + len(piece), "uploading"))

            saved_off = 2 * chunk_sz

            # Simulate mid-chunk network drop during chunk 2 (send half and drop TCP!)
            drop_piece = big_zip[saved_off:saved_off + chunk_sz]
            await c.raw(
                "PATCH", f"/v1/uploads/{uid}", drop_piece,
                {"Upload-Offset": str(saved_off), "Content-Type": "application/octet-stream"},
                truncate_at=len(drop_piece) // 2,
            )
            # Brief pause for broker abort cleanup
            await asyncio.sleep(0.05)

            # Re-POST with same fingerprint -> resumes cleanly at saved_off (200)!
            st, resumed = await c.json("POST", "/v1/uploads", {
                "target": "attachment",
                "filename": "chatgpt-export.zip",
                "size": len(big_zip),
                "thread_id": "t-1",
                "fingerprint": fp,
            })
            check("re-POST with same fingerprint resumes at exact pre-drop offset",
                  (st, resumed["id"], resumed["offset"]),
                  (200, uid, saved_off))

            # Wrong Upload-Offset -> 409 returning exact server offset
            st, _, raw = await c.raw(
                "PATCH", f"/v1/uploads/{uid}", b"1234",
                {"Upload-Offset": "0", "Content-Type": "application/octet-stream"},
            )
            conflict = json.loads(raw)
            check("wrong Upload-Offset -> 409 with confirmed offset",
                  (st, conflict["offset"], conflict["code"]),
                  (409, saved_off, "offset_mismatch"))

            # Finish remaining chunks from saved_off
            off = saved_off
            final_ans = None
            while off < len(big_zip):
                piece = big_zip[off:off + chunk_sz]
                st, _, raw = await c.raw(
                    "PATCH", f"/v1/uploads/{uid}", piece,
                    {"Upload-Offset": str(off), "Content-Type": "application/octet-stream"},
                )
                final_ans = json.loads(raw)
                assert st == 200, f"unexpected chunk status {st}: {final_ans}"
                off = final_ans["offset"]

            check("final chunk marks upload completed with result",
                  (final_ans["status"], final_ans["result"]["root"],
                   final_ans["result"]["name"]),
                  ("completed", "large", "chatgpt-export.zip"))

            stored_path = Path(final_ans["result"]["path"])
            check("stored file lives under LARGE_FILES_ROOT, NOT inside VAULT",
                  (stored_path.is_relative_to(large), stored_path.is_relative_to(vault)),
                  (True, False))
            check("stored file SHA-256 matches original byte-for-byte",
                  hashlib.sha256(stored_path.read_bytes()).hexdigest(), big_sha)
            check("stored file mode is 0644 (never executable)",
                  stat.S_IMODE(stored_path.stat().st_mode), 0o644)
            check("malicious ZIP member was never unpacked or extracted",
                  (root / "evil-never-extracted.sh").exists()
                  or (large / "evil-never-extracted.sh").exists(), False)
            check("staging part file was removed after atomic finalize",
                  (stage / uid / "data.part").exists(), False)

            # Lost final response recovery: GET /v1/uploads/<id> returns completed + result
            st, got_done = await c.json("GET", f"/v1/uploads/{uid}")
            check("GET /v1/uploads/<id> after completion recovers result",
                  (st, got_done["status"], got_done["result"]["path"]),
                  (200, "completed", str(stored_path)))

            # 5. Server._attachment accepts the large file & rejects dotfiles in large
            att_info = server_obj._attachment(str(stored_path))
            check("Server._attachment accepts uploaded large file",
                  (att_info["path"], att_info["root"], att_info["size"]),
                  (str(stored_path.resolve()), "large", len(big_zip)))
            (large / ".secret.zip").write_bytes(b"PK\x05\x06" + b"\x00" * 18)
            dot_rejected = False
            try:
                server_obj._attachment(str(large / ".secret.zip"))
            except broker_mod.BrokerError as exc:
                dot_rejected = exc.status == 400
            check("Server._attachment rejects dotfiles inside large-files", dot_rejected, True)
            (large / ".secret.zip").unlink()

            # 6. loam_threads.attachment_path resolves root='large' cleanly
            orig_lc_large = lc.LARGE_FILES
            lc.LARGE_FILES = large
            try:
                resolved_att = threads_rec.attachment_path({
                    "root": "large", "path": final_ans["result"]["rel_path"]
                })
                check("loam_threads.attachment_path resolves root='large'",
                      resolved_att, str(stored_path))
            finally:
                lc.LARGE_FILES = orig_lc_large

            # 7. Files root now exposes 'large' + browse, download, Range, resolve, rename, delete+restore
            st, roots_body = await c.json("GET", "/v1/files/roots")
            check("GET /v1/files/roots includes 'large' once non-empty",
                  "large" in [r["root"] for r in roots_body["roots"]], True)

            rel_path = final_ans["result"]["rel_path"]
            # Download with no 50 MiB limit (simulate DOWNLOAD_MAX = 1 MiB while file is 3 MiB!)
            orig_dl_max = files_api.DOWNLOAD_MAX
            files_api.DOWNLOAD_MAX = 1 * 1024 * 1024
            try:
                st, hdrs, dl_bytes = await c.raw(
                    "GET", f"/v1/files/download?root=large&path={rel_path}"
                )
                check("large file downloads past DOWNLOAD_MAX without 413",
                      (st, len(dl_bytes), hdrs.get("accept-ranges"),
                       hashlib.sha256(dl_bytes).hexdigest()),
                      (200, len(big_zip), "bytes", big_sha))
                # Byte-range request on large file
                st, rhdrs, rbytes = await c.raw(
                    "GET", f"/v1/files/download?root=large&path={rel_path}&range=bytes=0-1023"
                )
                check("large file supports byte Range requests (206)",
                      (st, len(rbytes), rbytes == big_zip[:1024],
                       rhdrs.get("content-range")),
                      (206, 1024, True, f"bytes 0-1023/{len(big_zip)}"))
            finally:
                files_api.DOWNLOAD_MAX = orig_dl_max

            # _from_host link resolution for large-files host paths
            st, res_host = await c.json("GET", f"/v1/files/resolve?ref={stored_path}")
            check("resolve recognizes host path inside large-files",
                  (st, res_host["status"], res_host["resource"]["root"],
                   res_host["resource"]["path"]),
                  (200, "found", "large", rel_path))

            # Archive on large root refused cleanly; vault archive excludes large-files
            st, _, _ = await c.raw("GET", "/v1/files/archive?root=large")
            check("archive on large root refused (404)", st, 404)

            # 8. Files target upload (> threshold inside vault/Notes -> relocated to large/Notes!)
            files_zip = make_zip_bytes(2_500_000, member_name="data.json")
            st, fsess = await c.json("POST", "/v1/uploads", {
                "target": "files",
                "root": "vault",
                "folder": "Notes",
                "filename": "My Export.zip",
                "size": len(files_zip),
            })
            check("Files upload > threshold from vault/Notes relocates to large/Notes",
                  (st, fsess["dest_root"], fsess["dest_folder"], fsess["relocated"]),
                  (201, "large", "Notes", True))
            off = 0
            f_ans = None
            while off < len(files_zip):
                piece = files_zip[off:off + fsess["chunk_bytes"]]
                st, _, raw = await c.raw(
                    "PATCH", f"/v1/uploads/{fsess['id']}", piece,
                    {"Upload-Offset": str(off), "Content-Type": "application/octet-stream"},
                )
                f_ans = json.loads(raw)
                off = f_ans["offset"]
            check("relocated Files upload lands at large/Notes/My Export.zip",
                  (f_ans["status"], f_ans["result"]["root"], f_ans["result"]["path"],
                   f_ans["result"]["relocated"]),
                  ("completed", "large", "Notes/My Export.zip", True))

            # Second upload with same filename never overwrites -> "My Export 2.zip"
            st, fsess2 = await c.json("POST", "/v1/uploads", {
                "target": "files", "root": "large", "folder": "Notes",
                "filename": "My Export.zip", "size": len(files_zip),
            })
            off = 0
            f_ans2 = None
            while off < len(files_zip):
                piece = files_zip[off:off + fsess2["chunk_bytes"]]
                st, _, raw = await c.raw(
                    "PATCH", f"/v1/uploads/{fsess2['id']}", piece,
                    {"Upload-Offset": str(off), "Content-Type": "application/octet-stream"},
                )
                f_ans2 = json.loads(raw)
                off = f_ans2["offset"]
            check("duplicate filename gets numbered copy instead of overwriting",
                  (f_ans2["result"]["name"], f_ans2["result"]["renamed"]),
                  ("My Export 2.zip", True))

            # Rename, delete, and restore in large root
            st, ren = await c.json("POST", "/v1/files/rename", {
                "root": "large", "path": "Notes/My Export 2.zip", "name": "Renamed Export.zip",
            })
            check("rename works in large root", (st, ren["path"]), (200, "Notes/Renamed Export.zip"))

            st, dele = await c.json("POST", "/v1/files/delete", {
                "root": "large", "path": "Notes/Renamed Export.zip",
            })
            check("delete moves large file to large-files trash",
                  (st, dele.get("ok"), (large / "Notes" / "Renamed Export.zip").exists()),
                  (200, True, False))
            st, rest = await c.json("POST", "/v1/files/restore", {
                "root": "large", "restore_id": dele["restore_id"],
            })
            check("restore brings deleted large file back",
                  (st, rest.get("ok"), (large / "Notes" / "Renamed Export.zip").exists()),
                  (200, True, True))

            # 9. Files upload <= threshold stays in vault!
            small_zip = make_zip_bytes(600_000, member_name="small.json")
            st, vsess = await c.json("POST", "/v1/uploads", {
                "target": "files", "root": "vault", "folder": "Notes",
                "filename": "small.zip", "size": len(small_zip),
            })
            check("Files upload <= threshold stays in vault",
                  (st, vsess["dest_root"], vsess["relocated"]), (201, "vault", False))
            off = 0
            while off < len(small_zip):
                piece = small_zip[off:off + vsess["chunk_bytes"]]
                st, _, raw = await c.raw(
                    "PATCH", f"/v1/uploads/{vsess['id']}", piece,
                    {"Upload-Offset": str(off), "Content-Type": "application/octet-stream"},
                )
                v_ans = json.loads(raw)
                off = v_ans["offset"]
            check("small resumable upload lands in vault/Notes/small.zip",
                  (v_ans["status"], (vault / "Notes" / "small.zip").is_file()),
                  ("completed", True))

            # 10. attach_from_file: large file in place (zero copy) + vault file copied
            st, from_large = await c.json("POST", "/v1/attachments/from-file", {
                "root": "large", "path": "Notes/My Export.zip",
            })
            check("POST /v1/attachments/from-file references large file in place",
                  (st, from_large["attachments"][0]["path"], from_large["attachments"][0]["root"]),
                  (201, str(large / "Notes" / "My Export.zip"), "large"))

            st, from_vault = await c.json("POST", "/v1/attachments/from-file", {
                "root": "vault", "path": "Notes/small.zip",
            })
            check("POST /v1/attachments/from-file copies vault file into attachments",
                  (st, Path(from_vault["attachments"][0]["path"]).is_relative_to(cfg.ATTACHMENT_ROOT)),
                  (201, True))

            # 11. Untrusted / spoofed / forbidden upload refusals
            # Spoofed .zip (invalid magic bytes) -> rejected on chunk 0, nothing saved
            st, bad_sess = await c.json("POST", "/v1/uploads", {
                "target": "files", "root": "vault", "folder": "Notes",
                "filename": "spoofed.zip", "size": 1024,
            })
            st, _, raw = await c.raw(
                "PATCH", f"/v1/uploads/{bad_sess['id']}", b"#!/bin/bash\nrm -rf /" + b"X" * 1004,
                {"Upload-Offset": "0", "Content-Type": "application/octet-stream"},
            )
            bad_ans = json.loads(raw)
            check("spoofed .zip rejected on chunk 0 (415) and session cleaned up",
                  (st, bad_ans.get("code"), (stage / bad_sess["id"]).exists(),
                   (vault / "Notes" / "spoofed.zip").exists()),
                  (415, "invalid_magic", False, False))

            # Unsupported extension -> 415 before any byte moves
            st, exe_ans = await c.json("POST", "/v1/uploads", {
                "target": "attachment", "filename": "virus.exe", "size": 4096,
            })
            check("unsupported .exe refused before upload starts (415)", st, 415)

            # Read-only folder -> 403 before any byte moves
            st, ro_ans = await c.json("POST", "/v1/uploads", {
                "target": "files", "root": "vault", "folder": "15_CONVERSATIONS",
                "filename": "x.zip", "size": 4096,
            })
            check("upload into read-only 15_CONVERSATIONS refused (403)", st, 403)

            # Over 10 GiB hard ceiling -> 413 before any byte moves
            st, huge_ans = await c.json("POST", "/v1/uploads", {
                "target": "attachment", "filename": "massive.zip",
                "size": cfg.RESUMABLE_UPLOAD_MAX_BYTES + 1,
            })
            check("upload over 10 GiB ceiling refused (413) with plain message",
                  (st, "10 GB" in huge_ans.get("error", "")), (413, True))

            # 12. Real disk-full protection (507) before a byte moves!
            # (a) Real statvfs on temp filesystem (or deterministic reserve)
            budget = uploads_api.disk_budget(large)
            # Requesting more than available (capped within 10 GiB):
            # Force reserve so available = 1 MiB, then request 2 MiB -> 507!
            os.environ["LOAM_UPLOAD_DISK_RESERVE_BYTES"] = str(max(0, budget["free"] - 1024 * 1024))
            st, full_ans = await c.json("POST", "/v1/uploads", {
                "target": "attachment", "filename": "export.zip", "size": 2 * 1024 * 1024,
            })
            check("disk-full refused with 507 before any byte moves",
                  (st, full_ans.get("code"), "Not enough room" in full_ans.get("error", "")),
                  (507, "disk_full", True))

            # (b) Zero room available -> 507 with plain message
            os.environ["LOAM_UPLOAD_DISK_RESERVE_BYTES"] = str(budget["free"] + 1024 * 1024)
            st, zero_ans = await c.json("POST", "/v1/uploads", {
                "target": "files", "root": "vault", "folder": "Notes",
                "filename": "note.zip", "size": 500_000,
            })
            check("zero-room disk refused with 507 plain message",
                  (st, zero_ans.get("code"), "out of space" in zero_ans.get("error", "")),
                  (507, "disk_full", True))

            # (c) Concurrent in-flight reservation prevents overcommit, and DELETE frees it
            os.environ["LOAM_UPLOAD_DISK_RESERVE_BYTES"] = str(max(0, budget["free"] - 5 * 1024 * 1024))
            st1, r1 = await c.json("POST", "/v1/uploads", {
                "target": "attachment", "filename": "a.zip", "size": 3 * 1024 * 1024,
            })
            st2, r2 = await c.json("POST", "/v1/uploads", {
                "target": "attachment", "filename": "b.zip", "size": 3 * 1024 * 1024,
            })
            check("second concurrent upload exceeding remaining budget -> 507",
                  (st1, st2, r2.get("code")), (201, 507, "disk_full"))
            st_del, _ = await c.json("DELETE", f"/v1/uploads/{r1['id']}")
            st3, r3 = await c.json("POST", "/v1/uploads", {
                "target": "attachment", "filename": "b.zip", "size": 3 * 1024 * 1024,
            })
            check("DELETE frees reserved space so next upload succeeds",
                  (st_del, st3), (200, 201))
            await c.json("DELETE", f"/v1/uploads/{r3['id']}")

            # (d) Real OS statvfs check without reserve override if /tmp is < 10 GiB
            os.environ.pop("LOAM_UPLOAD_DISK_RESERVE_BYTES", None)
            real_budget = uploads_api.disk_budget(large)
            if real_budget["available"] < cfg.RESUMABLE_UPLOAD_MAX_BYTES:
                req_sz = min(cfg.RESUMABLE_UPLOAD_MAX_BYTES, real_budget["available"] + 100 * 1024 * 1024)
                st_real, real_full = await c.json("POST", "/v1/uploads", {
                    "target": "attachment", "filename": "real-too-big-for-disk.zip", "size": req_sz,
                })
                check("real kernel statvfs refuses upload larger than free tmpfs space (507)",
                      (st_real, real_full.get("code")), (507, "disk_full"))

            # 13. Trash pressure sweep reclaims old large-files/.trash
            st, dele2 = await c.json("POST", "/v1/files/delete", {
                "root": "large", "path": "Notes/Renamed Export.zip",
            })
            trash_entry = large / ".trash" / "loam-files-trash" / dele2["restore_id"]
            old_ts = time.time() - 3600
            os.utime(trash_entry, (old_ts, old_ts))
            swept = uploads_api.sweep_large_trash(max_age_s=600)
            check("sweep_large_trash reclaims aged trashed large file",
                  (swept["removed"], not trash_entry.exists(), swept["reclaimed_bytes"] >= len(files_zip)),
                  (1, True, True))

            # 14. loam_storage.survey reports large_files group when present
            groups = storage_api.survey(vault, spaces, [vault / "15_CONVERSATIONS"],
                                        vault.stat().st_dev, large_files=large)
            check("loam_storage.survey includes positive large_files group",
                  "large_files" in groups and groups["large_files"] > 0, True)

            # 15. bin/vault-autocommit holds back > max_file_mb files
            git_origin = root / "git-origin.git"
            subprocess.run(["git", "init", "--bare", "-b", "main", "-q", str(git_origin)], check=True)
            git_vault = root / "git-vault"
            git_vault.mkdir()
            subprocess.run(["git", "init", "-b", "main", "-q"], cwd=git_vault, check=True)
            subprocess.run(["git", "remote", "add", "origin", str(git_origin)], cwd=git_vault, check=True)
            (git_vault / "small.md").write_text("hello\n", encoding="utf-8")
            (git_vault / "giant.bin").write_bytes(b"\x00" * (2 * 1000 * 1000))
            scratch_toml = root / "auto.toml"
            scratch_toml.write_text(
                f'[paths]\nhome = "{root}"\nvault = "{git_vault}"\n'
                f'large_files = "{large}"\nworkspaces = "{spaces}"\n'
                f'state = "{root / "st"}"\nlogs = "{root / "logs"}"\n'
                f'jobs = "{root / "jobs"}"\nprojects = "{root / "proj"}"\n'
                f'plugins = "{root / "plug"}"\nreviewer_state = "{root / "rev"}"\n'
                f'secrets_env = "{root / "sec.env"}"\nwake_env = "{root / "wake.env"}"\n'
                f'user_unit_dir = "{root / "units"}"\n'
                f'[git.autocommit]\nname = "Test"\nemail = "test@example.invalid"\nmax_file_mb = 1\n',
                encoding="utf-8",
            )
            env = {**os.environ, "LOAM_CONFIG": str(scratch_toml)}
            res = subprocess.run([str(AGENTS / "bin" / "vault-autocommit")],
                                 env=env, capture_output=True, text=True, check=False)
            committed = subprocess.run(["git", "ls-files"], cwd=git_vault,
                                       capture_output=True, text=True, check=True).stdout.splitlines()
            check("bin/vault-autocommit commits small.md and holds back >1MB giant.bin",
                  (res.returncode, "small.md" in committed, "giant.bin" in committed),
                  (0, True, False))

        finally:
            srv.close()
            if hasattr(srv, "close_clients"):
                srv.close_clients()
            try:
                await asyncio.wait_for(srv.wait_closed(), timeout=2.0)
            except asyncio.TimeoutError:
                pass
            cfg.VAULT = orig_vault
            cfg.ATTACHMENT_ROOT = orig_att
            cfg.LARGE_FILES_ROOT = orig_large
            cfg.AI_LABS = orig_ai
            cfg.LARGE_FILE_THRESHOLD = orig_thr
            cfg.RESUMABLE_UPLOAD_CHUNK_BYTES = orig_chunk
            if orig_env_dir is None:
                os.environ.pop("LOAM_UPLOADS_DIR", None)
            else:
                os.environ["LOAM_UPLOADS_DIR"] = orig_env_dir
            if orig_env_res is None:
                os.environ.pop("LOAM_UPLOAD_DISK_RESERVE_BYTES", None)
            else:
                os.environ["LOAM_UPLOAD_DISK_RESERVE_BYTES"] = orig_env_res


asyncio.run(run_suite())
print(f"\nFAILURES: {failures}")
sys.exit(1 if failures else 0)
