"""Resumable chunked uploads for Loam threads and Files.

Large files (over ``cfg.LARGE_FILE_THRESHOLD``, 50 MiB) land under
``cfg.LARGE_FILES_ROOT`` (default ``~/large-files``) on the data disk,
outside the vault's git history and Syncthing tree, and are visible in
Files under the ``Large files`` root. Smaller resumable uploads
(10 MiB to 50 MiB) land in the requested vault location as before.

Untrusted archives are never unpacked, opened, or executed here. Chunks
stream sequentially into a staging file on the same filesystem as the
destination, are checked only for expected leading magic bytes on chunk 0,
and finalize atomically with ``os.link`` + ``os.unlink`` (never overwriting
an existing file, mode 0644).
"""

from __future__ import annotations

import errno
import fcntl
import json
import os
import re
import secrets
import shutil
import stat
import time
from datetime import datetime, timezone
from pathlib import Path

import loam_broker as cfg
import loam_config as lc
import loam_files as files_api

STALE_SESSION_S = 48 * 3600
COMPLETED_KEEP_S = 24 * 3600
LARGE_TRASH_KEEP_S = 24 * 3600
LARGE_TRASH_PRESSURE_S = 600

# Match lib/loam_check.py's disk floor (4 GB or 10% of disk), capped at 25%
# so small test partitions (such as a 4 GB tmpfs) stay usable while still
# enforcing a real reserve.
DISK_RESERVE_MIN = 4 * 10**9
DISK_RESERVE_PCT = 0.10
DISK_RESERVE_MAX_PCT = 0.25

CHUNK_SLICE = 256 * 1024
MAGIC_PEEK = 4096
SESSION_ID_RE = re.compile(r"^[0-9a-f]{24,32}$")
STAGE_DIR_NAME = ".loam-uploads"


class UploadError(Exception):
    def __init__(self, status: int, message: str, **extra) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.extra = extra

    def body(self) -> dict:
        return {"error": self.message, **self.extra}


def human_size(n: int) -> str:
    if n >= 1024**3:
        v = n / (1024**3)
        return f"{int(v)} GB" if n % (1024**3) == 0 else f"{v:.1f} GB"
    if n >= 1024**2:
        v = n / (1024**2)
        return f"{int(v)} MB" if n % (1024**2) == 0 else f"{v:.1f} MB"
    if n >= 1024:
        return f"{max(1, n // 1024)} KB"
    return f"{n} B"


def _now_ts() -> float:
    return time.time()


def _iso(ts: float | None = None) -> str:
    return datetime.fromtimestamp(
        _now_ts() if ts is None else ts, timezone.utc
    ).strftime("%Y-%m-%dT%H:%M:%SZ")


def uploads_base() -> Path:
    """Directory holding upload session metadata, locks, and same-device parts."""
    env = os.environ.get("LOAM_UPLOADS_DIR")
    if env:
        return Path(env)
    if cfg.VAULT == lc.VAULT and cfg.LARGE_FILES_ROOT == lc.LARGE_FILES:
        return lc.STATE / "uploads"
    return cfg.LARGE_FILES_ROOT.parent / STAGE_DIR_NAME


def _nearest_existing(path: Path) -> Path:
    cur = path
    while not cur.exists() and cur != cur.parent:
        cur = cur.parent
    return cur


def _same_device(a: Path, b: Path) -> bool:
    try:
        return os.stat(_nearest_existing(a)).st_dev == os.stat(_nearest_existing(b)).st_dev
    except OSError:
        return False


def disk_reserve(total_bytes: int) -> int:
    env = os.environ.get("LOAM_UPLOAD_DISK_RESERVE_BYTES")
    if env is not None and env.strip() != "":
        try:
            return max(0, int(env))
        except ValueError:
            pass
    if total_bytes <= 0:
        return DISK_RESERVE_MIN
    return min(
        max(DISK_RESERVE_MIN, int(total_bytes * DISK_RESERVE_PCT)),
        int(total_bytes * DISK_RESERVE_MAX_PCT),
    )


def _statvfs_path(path: Path) -> tuple[int, int, int]:
    """Return ``(dev, total_bytes, avail_bytes)`` for ``path``'s filesystem."""
    target = _nearest_existing(path)
    st = os.stat(target)
    sv = os.statvfs(target)
    total = sv.f_blocks * sv.f_frsize
    avail = sv.f_bavail * sv.f_frsize
    return st.st_dev, total, avail


def _iter_metas() -> list[tuple[Path, dict]]:
    base = uploads_base()
    if not base.is_dir():
        return []
    out: list[tuple[Path, dict]] = []
    try:
        entries = list(base.iterdir())
    except OSError:
        return []
    for entry in entries:
        if not entry.is_dir() or not SESSION_ID_RE.fullmatch(entry.name):
            continue
        meta_path = entry / "meta.json"
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(meta, dict):
            out.append((entry, meta))
    return out


def _inflight_remaining(dev: int, *, exclude_id: str | None = None) -> int:
    total = 0
    for _, meta in _iter_metas():
        if meta.get("status") != "uploading":
            continue
        if exclude_id and meta.get("id") == exclude_id:
            continue
        part = Path(meta.get("part_path", ""))
        try:
            part_dev = os.stat(_nearest_existing(part)).st_dev
        except OSError:
            continue
        if part_dev != dev:
            continue
        size = int(meta.get("size") or 0)
        offset = int(meta.get("offset") or 0)
        total += max(0, size - offset)
    return total


def disk_budget(dest_path: Path | None = None, *, exclude_id: str | None = None) -> dict:
    """Space available for new upload bytes on ``dest_path``'s filesystem."""
    target = dest_path if dest_path is not None else cfg.LARGE_FILES_ROOT
    dev, total, free = _statvfs_path(target)
    reserve = disk_reserve(total)
    inflight = _inflight_remaining(dev, exclude_id=exclude_id)
    available = max(0, free - reserve - inflight)
    return {
        "total": total,
        "free": free,
        "reserve": reserve,
        "inflight": inflight,
        "available": available,
        "max_file_bytes": min(cfg.RESUMABLE_UPLOAD_MAX_BYTES, available),
    }


def available_bytes(dest_path: Path | None = None) -> int:
    try:
        return disk_budget(dest_path)["max_file_bytes"]
    except OSError:
        return 0


def _write_meta_atomic(session_dir: Path, meta: dict) -> None:
    session_dir.mkdir(parents=True, exist_ok=True)
    tmp = session_dir / f".meta-{secrets.token_hex(4)}.tmp"
    payload = json.dumps(meta, ensure_ascii=False, indent=2) + "\n"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        view = memoryview(payload.encode("utf-8"))
        while view:
            view = view[os.write(fd, view):]
    finally:
        os.close(fd)
    os.replace(tmp, session_dir / "meta.json")


def _cleanup_session_files(session_dir: Path, meta: dict | None = None) -> None:
    part_raw = meta.get("part_path") if isinstance(meta, dict) else None
    if isinstance(part_raw, str) and part_raw:
        try:
            os.unlink(part_raw)
        except OSError:
            pass
    try:
        shutil.rmtree(session_dir)
    except OSError:
        pass


def sweep_stale(*, stale_s: float = STALE_SESSION_S,
                completed_s: float = COMPLETED_KEEP_S) -> dict:
    """Remove abandoned incomplete sessions and old completed receipts."""
    now = _now_ts()
    removed = 0
    reclaimed = 0
    for session_dir, meta in _iter_metas():
        status = meta.get("status")
        stamp = float(meta.get("updated_ts") or meta.get("created_ts") or 0)
        age = now - stamp
        limit = completed_s if status == "completed" else stale_s
        if age < limit:
            continue
        lock_path = session_dir / "lock"
        try:
            lfd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        except OSError:
            continue
        try:
            try:
                fcntl.flock(lfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            part_raw = meta.get("part_path")
            if isinstance(part_raw, str) and part_raw:
                try:
                    reclaimed += os.stat(part_raw).st_size
                except OSError:
                    pass
            _cleanup_session_files(session_dir, meta)
            removed += 1
        finally:
            os.close(lfd)
    return {"removed": removed, "reclaimed_bytes": reclaimed}


def sweep_large_trash(*, max_age_s: float = LARGE_TRASH_KEEP_S) -> dict:
    """Remove old trashed files from ``large-files/.trash/loam-files-trash``."""
    trash = cfg.LARGE_FILES_ROOT / files_api.TRASH_PARENT / files_api.TRASH
    if not trash.is_dir() or trash.is_symlink():
        return {"removed": 0, "reclaimed_bytes": 0}
    now = _now_ts()
    removed = 0
    reclaimed = 0
    try:
        entries = list(trash.iterdir())
    except OSError:
        return {"removed": 0, "reclaimed_bytes": 0}
    for entry in entries:
        if entry.is_symlink() or not entry.is_dir():
            continue
        try:
            st = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        if now - st.st_mtime < max_age_s:
            continue
        file_path = entry / "file"
        try:
            if file_path.exists() and not file_path.is_symlink():
                reclaimed += file_path.stat(follow_symlinks=False).st_size
        except OSError:
            pass
        try:
            shutil.rmtree(entry)
            removed += 1
        except OSError:
            pass
    return {"removed": removed, "reclaimed_bytes": reclaimed}


def _public_view(meta: dict) -> dict:
    out = {
        "id": meta["id"],
        "status": meta["status"],
        "target": meta["target"],
        "filename": meta["requested_name"],
        "size": meta["size"],
        "offset": meta["offset"],
        "chunk_bytes": cfg.RESUMABLE_UPLOAD_CHUNK_BYTES,
        "dest_root": meta["dest_root"],
        "dest_folder": meta["dest_rel_folder"],
        "relocated": bool(meta.get("relocated")),
        "large": meta["dest_root"] == "large",
        "created_at": meta["created_at"],
        "updated_at": meta["updated_at"],
    }
    if meta.get("thread_id"):
        out["thread_id"] = meta["thread_id"]
    if meta.get("requested_root"):
        out["requested_root"] = meta["requested_root"]
    if meta.get("fingerprint"):
        out["fingerprint"] = meta["fingerprint"]
    if meta.get("result") is not None:
        out["result"] = meta["result"]
    return out


def _check_room(dest_path: Path, needed: int, *, exclude_id: str | None = None,
                reclaim: bool = True) -> dict:
    budget = disk_budget(dest_path, exclude_id=exclude_id)
    if needed <= budget["available"]:
        return budget
    if reclaim:
        sweep_stale()
        sweep_large_trash(max_age_s=LARGE_TRASH_PRESSURE_S)
        budget = disk_budget(dest_path, exclude_id=exclude_id)
        if needed <= budget["available"]:
            return budget
    avail = budget["available"]
    if avail <= 0:
        msg = ("Your server is almost out of space, so this upload can't start. "
               "Free up some space in Files and try again.")
    else:
        msg = (f"Not enough room on your server for this file ({human_size(needed)}). "
               f"Only {human_size(avail)} is free right now. "
               f"Free up some space in Files and try again.")
    raise UploadError(
        507,
        msg,
        code="disk_full",
        needed_bytes=needed,
        available_bytes=avail,
        reserve_bytes=budget["reserve"],
    )


def _resolve_target(payload: dict) -> dict:
    target = payload.get("target")
    if target not in ("attachment", "files"):
        raise UploadError(400, "`target` must be 'attachment' or 'files'")

    raw_size = payload.get("size")
    if not isinstance(raw_size, int) or isinstance(raw_size, bool) or raw_size < 0:
        raise UploadError(400, "`size` must be a non-negative integer number of bytes")
    size = raw_size

    raw_name = payload.get("filename")
    if not isinstance(raw_name, str) or not raw_name.strip():
        raise UploadError(400, "`filename` is required")

    if size > cfg.RESUMABLE_UPLOAD_MAX_BYTES:
        raise UploadError(
            413,
            f"This file is {human_size(size)}. Uploads can be up to "
            f"{human_size(cfg.RESUMABLE_UPLOAD_MAX_BYTES)} each.",
            code="too_large",
            size=size,
            max_bytes=cfg.RESUMABLE_UPLOAD_MAX_BYTES,
        )

    if target == "attachment":
        app_name = payload.get("app") or "loam-ui"
        if not isinstance(app_name, str) or not app_name.strip():
            app_name = "loam-ui"
        thread_id = payload.get("thread_id")
        if thread_id is not None and not isinstance(thread_id, str):
            thread_id = None
        name = cfg.sanitise_name(raw_name)
        mtype = cfg.attachment_type(name)
        if not mtype:
            ext = files_api._ext(name)
            raise UploadError(
                415,
                (f"Loam can't attach .{ext} files yet." if ext
                 else "This file needs an extension so Loam knows what kind of file it is."),
                code="unsupported_type",
            )
        ext = files_api._ext(name)
        is_large = size > cfg.LARGE_FILE_THRESHOLD
        if is_large:
            dest_root = "large"
            dest_dir = cfg.large_attachment_dir()
            dest_rel_folder = dest_dir.relative_to(cfg.LARGE_FILES_ROOT).as_posix()
            dest_root_path = cfg.LARGE_FILES_ROOT
        else:
            dest_root = "vault"
            dest_dir = cfg.attachment_dir(app_name)
            dest_rel_folder = dest_dir.relative_to(cfg.VAULT).as_posix()
            dest_root_path = cfg.VAULT
        return {
            "target": "attachment",
            "app": cfg.sanitise_name(app_name),
            "thread_id": thread_id,
            "requested_name": name,
            "ext": ext,
            "media_type": mtype,
            "size": size,
            "requested_root": dest_root,
            "dest_root": dest_root,
            "dest_root_path": dest_root_path,
            "dest_rel_folder": dest_rel_folder,
            "relocated": False,
        }

    # target == "files"
    req_root = payload.get("root") or "vault"
    if not isinstance(req_root, str):
        raise UploadError(400, "`root` must be a string")
    try:
        files_api._check_root(req_root)
        parent = files_api.parse_path(payload.get("folder"))
        name = files_api.upload_name(raw_name)
        files_api._creatable(req_root, parent, name)
    except files_api.FilesError as exc:
        raise UploadError(exc.status, exc.message, **exc.extra) from None

    # Verify the target folder exists when uploading into vault (for large,
    # non-existent parent folders are created safely at finalize time if
    # relocated from vault).
    if req_root == "vault":
        try:
            fd = files_api._walk("vault", parent)
            os.close(fd)
        except files_api.FilesError as exc:
            raise UploadError(exc.status, exc.message, **exc.extra) from None
    elif req_root == "large" and parent:
        try:
            fd = files_api._walk("large", parent)
            os.close(fd)
        except files_api.FilesError as exc:
            raise UploadError(exc.status, exc.message, **exc.extra) from None

    ext = files_api._ext(name)
    if ext not in files_api.UPLOAD_TYPES:
        raise UploadError(
            415,
            (f"Files doesn't upload .{ext} files yet." if ext
             else "A file needs a name with an extension."),
            code="unsupported_type",
            types=sorted(files_api.UPLOAD_TYPES),
        )

    is_large = req_root == "large" or size > cfg.LARGE_FILE_THRESHOLD
    dest_root = "large" if is_large else "vault"
    dest_root_path = cfg.LARGE_FILES_ROOT if dest_root == "large" else cfg.VAULT
    dest_rel_folder = "/".join(parent)
    return {
        "target": "files",
        "app": None,
        "thread_id": None,
        "requested_name": name,
        "ext": ext,
        "media_type": files_api.UPLOAD_TYPES[ext],
        "size": size,
        "requested_root": req_root,
        "dest_root": dest_root,
        "dest_root_path": dest_root_path,
        "dest_rel_folder": dest_rel_folder,
        "relocated": dest_root != req_root,
    }


def _reconcile_offset(meta: dict) -> int:
    offset = int(meta.get("offset") or 0)
    if meta.get("status") != "uploading":
        return offset
    part = Path(meta.get("part_path", ""))
    try:
        on_disk = part.stat(follow_symlinks=False).st_size
    except OSError:
        on_disk = 0
    if on_disk < offset:
        offset = on_disk
        meta["offset"] = offset
    return offset


def create_or_resume(payload: dict) -> tuple[int, dict]:
    """Start a resumable upload session, or resume an existing incomplete one
    matching the same client ``fingerprint`` and destination."""
    if not isinstance(payload, dict):
        raise UploadError(400, "request body must be a JSON object")
    spec = _resolve_target(payload)

    fp_raw = payload.get("fingerprint")
    fingerprint = fp_raw.strip()[:256] if isinstance(fp_raw, str) and fp_raw.strip() else None

    if fingerprint:
        for session_dir, meta in _iter_metas():
            if meta.get("status") != "uploading":
                continue
            if (meta.get("fingerprint") == fingerprint
                    and meta.get("target") == spec["target"]
                    and meta.get("size") == spec["size"]
                    and meta.get("requested_name") == spec["requested_name"]
                    and meta.get("dest_root") == spec["dest_root"]
                    and meta.get("dest_rel_folder") == spec["dest_rel_folder"]):
                part = Path(meta.get("part_path", ""))
                if not part.exists():
                    continue
                offset = _reconcile_offset(meta)
                remaining = max(0, spec["size"] - offset)
                _check_room(spec["dest_root_path"], remaining, exclude_id=meta["id"])
                meta["updated_ts"] = _now_ts()
                meta["updated_at"] = _iso(meta["updated_ts"])
                _write_meta_atomic(session_dir, meta)
                return 200, _public_view(meta)

    _check_room(spec["dest_root_path"], spec["size"])

    upload_id = secrets.token_hex(16)
    base = uploads_base()
    session_dir = base / upload_id
    session_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(session_dir, 0o700)

    if _same_device(session_dir, spec["dest_root_path"]):
        part_path = session_dir / "data.part"
    else:
        stage_root = spec["dest_root_path"] / STAGE_DIR_NAME
        stage_root.mkdir(parents=True, exist_ok=True)
        os.chmod(stage_root, 0o700)
        part_path = stage_root / f"{upload_id}.part"

    fd = os.open(part_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644)
    os.close(fd)

    now = _now_ts()
    meta = {
        "id": upload_id,
        "status": "uploading",
        "target": spec["target"],
        "app": spec["app"],
        "thread_id": spec["thread_id"],
        "requested_name": spec["requested_name"],
        "ext": spec["ext"],
        "media_type": spec["media_type"],
        "size": spec["size"],
        "offset": 0,
        "requested_root": spec["requested_root"],
        "dest_root": spec["dest_root"],
        "dest_root_path": str(spec["dest_root_path"]),
        "dest_rel_folder": spec["dest_rel_folder"],
        "relocated": spec["relocated"],
        "fingerprint": fingerprint,
        "part_path": str(part_path),
        "created_ts": now,
        "updated_ts": now,
        "created_at": _iso(now),
        "updated_at": _iso(now),
        "result": None,
    }
    _write_meta_atomic(session_dir, meta)
    return 201, _public_view(meta)


def _session_dir(upload_id: str) -> Path:
    if not isinstance(upload_id, str) or not SESSION_ID_RE.fullmatch(upload_id):
        raise UploadError(404, "upload not found")
    session_dir = uploads_base() / upload_id
    if not session_dir.is_dir():
        raise UploadError(404, "upload not found")
    return session_dir


def _load_meta(session_dir: Path) -> dict:
    try:
        meta = json.loads((session_dir / "meta.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise UploadError(404, "upload not found") from None
    if not isinstance(meta, dict):
        raise UploadError(404, "upload not found")
    return meta


def get_status(upload_id: str) -> dict:
    session_dir = _session_dir(upload_id)
    meta = _load_meta(session_dir)
    if meta.get("status") == "uploading":
        old = meta.get("offset")
        if _reconcile_offset(meta) != old:
            _write_meta_atomic(session_dir, meta)
    return _public_view(meta)


def list_active() -> list[dict]:
    sweep_stale()
    rows = []
    for session_dir, meta in _iter_metas():
        if meta.get("status") != "uploading":
            continue
        part = Path(meta.get("part_path", ""))
        if not part.exists():
            continue
        _reconcile_offset(meta)
        rows.append(_public_view(meta))
    rows.sort(key=lambda r: r["updated_at"], reverse=True)
    return rows


def cancel(upload_id: str) -> dict:
    session_dir = _session_dir(upload_id)
    lock_path = session_dir / "lock"
    lfd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        try:
            fcntl.flock(lfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise UploadError(409, "Upload is currently receiving data; try cancelling again in a moment.") from None
        meta = _load_meta(session_dir)
        _cleanup_session_files(session_dir, meta)
        return {"ok": True, "id": upload_id}
    finally:
        os.close(lfd)


def _mkdir_safe_chain(root_dir: Path, parts: list[str]) -> int:
    """Ensure ``root_dir`` and each component in ``parts`` exist as real
    directories (never traversing symlinks), returning an open fd on the leaf."""
    root_dir.mkdir(parents=True, exist_ok=True)
    dfd = os.open(root_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for part in parts:
            try:
                os.mkdir(part, 0o755, dir_fd=dfd)
            except FileExistsError:
                pass
            nfd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dfd)
            os.close(dfd)
            dfd = nfd
    except BaseException:
        os.close(dfd)
        raise
    return dfd


def _finalize_link(part_path: Path, dest_dfd: int, candidates: list[str]) -> str:
    """Atomically link ``part_path`` into ``dest_dfd`` under the first free
    name in ``candidates``, never overwriting, then unlink ``part_path``."""
    os.chmod(part_path, 0o644)
    part_dir = os.open(part_path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for name in candidates:
            try:
                os.link(
                    part_path.name,
                    name,
                    src_dir_fd=part_dir,
                    dst_dir_fd=dest_dfd,
                    follow_symlinks=False,
                )
                try:
                    os.unlink(part_path.name, dir_fd=part_dir)
                except OSError:
                    pass
                try:
                    os.fsync(dest_dfd)
                except OSError:
                    pass
                return name
            except FileExistsError:
                continue
        raise UploadError(409, f"Too many files named like {candidates[0]}; rename one and try again.")
    finally:
        os.close(part_dir)


def _attachment_candidates(name: str) -> list[str]:
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    out = [name]
    for n in range(1, 1000):
        out.append(f"{stem}-{n}.{ext}" if ext else f"{stem}-{n}")
    return out


def _files_candidates(name: str) -> list[str]:
    return [name if n == 1 else files_api._numbered(name, n)
            for n in range(1, files_api.UPLOAD_SUFFIX_MAX + 1)]


def _finalize(meta: dict) -> dict:
    part_path = Path(meta["part_path"])
    dest_root = meta["dest_root"]
    dest_root_path = Path(meta["dest_root_path"])
    rel_parts = files_api.parse_path(meta["dest_rel_folder"])
    name = meta["requested_name"]
    ext = meta["ext"]
    size = meta["size"]

    if meta["target"] == "attachment":
        dfd = _mkdir_safe_chain(dest_root_path, rel_parts)
        try:
            final_name = _finalize_link(part_path, dfd, _attachment_candidates(name))
        finally:
            os.close(dfd)
        final_parts = rel_parts + [final_name]
        final_path = dest_root_path.joinpath(*final_parts)
        return {
            "kind": "attachment",
            "path": str(final_path),
            "name": final_name,
            "type": meta["media_type"],
            "size": size,
            "root": dest_root,
            "rel_path": "/".join(final_parts),
            "link": files_api.link(dest_root, final_parts),
            "large": dest_root == "large",
        }

    # target == "files"
    provenance = False
    if dest_root == "vault" and ext in ("md", "markdown") and size <= files_api.TEXT_WRITE_MAX:
        raw_bytes = part_path.read_bytes()
        try:
            if b"\x00" in raw_bytes:
                raise UnicodeDecodeError("utf-8", raw_bytes, 0, 1, "NUL")
            text = raw_bytes.decode("utf-8").removeprefix("\ufeff")
        except UnicodeDecodeError:
            raise UploadError(415, f"{name} is not UTF-8 text; a Markdown note is.") from None
        stamped = files_api.with_provenance("vault", rel_parts + [name], text, created=True)
        stamped_bytes = stamped.encode("utf-8")
        if stamped_bytes != raw_bytes:
            provenance = True
            part_path.write_bytes(stamped_bytes)

    if dest_root == "large":
        dfd = _mkdir_safe_chain(dest_root_path, rel_parts)
    else:
        try:
            dfd = files_api._walk("vault", rel_parts)
        except files_api.FilesError as exc:
            raise UploadError(exc.status, exc.message, **exc.extra) from None
    try:
        final_name = _finalize_link(part_path, dfd, _files_candidates(name))
        st = os.stat(final_name, dir_fd=dfd, follow_symlinks=False)
        row = files_api._entry(dest_root, rel_parts + [final_name], st)
    finally:
        os.close(dfd)

    if dest_root == "vault":
        import loam_recent  # noqa: PLC0415
        loam_recent.record_write(
            "/".join(rel_parts + [final_name]),
            kind="owner",
            actor=lc.OWNER_ID,
            source="app",
            vault=files_api.root_path("vault"),
        )
    row.update({
        "kind": "file",
        "upload_kind": "files",
        "requested_name": name,
        "renamed": final_name != name,
        "relocated": bool(meta.get("relocated")),
        "requested_root": meta.get("requested_root"),
        "large": dest_root == "large",
        "provenance": provenance,
    })
    return row


class ChunkWriter:
    """Locked sequential writer for one chunk of a resumable upload."""

    def __init__(self, session_dir: Path, lock_fd: int, data_fd: int,
                 meta: dict, expected_offset: int, chunk_length: int) -> None:
        self.session_dir = session_dir
        self._lock_fd = lock_fd
        self._data_fd = data_fd
        self.meta = meta
        self.expected_offset = expected_offset
        self.chunk_length = chunk_length
        self.written = 0
        self._head = bytearray()
        self._magic_checked = expected_offset > 0
        self._closed = False

    def _check_magic(self) -> None:
        if self._magic_checked:
            return
        self._magic_checked = True
        ext = self.meta["ext"]
        if not files_api._magic_ok(ext, bytes(self._head)):
            name = self.meta["requested_name"]
            self._close_fds()
            _cleanup_session_files(self.session_dir, self.meta)
            raise UploadError(
                415,
                f"{name} doesn't look like a valid .{ext} file (its file header doesn't match).",
                code="invalid_magic",
            )

    def write(self, data: bytes) -> None:
        if self._closed or not data:
            return
        if self.written + len(data) > self.chunk_length:
            raise UploadError(400, "received more bytes than Content-Length declared")
        if not self._magic_checked:
            need = MAGIC_PEEK - len(self._head)
            if need > 0:
                self._head.extend(data[:need])
            if len(self._head) >= MAGIC_PEEK:
                self._check_magic()
        view = memoryview(data)
        try:
            while view:
                n = os.write(self._data_fd, view)
                view = view[n:]
                self.written += n
        except OSError as exc:
            if exc.errno == errno.ENOSPC:
                raise UploadError(
                    507,
                    "Your server ran out of space while saving this file. "
                    "Free up some space in Files and try again.",
                    code="disk_full",
                ) from None
            raise UploadError(500, f"Could not write uploaded data: {exc.strerror}") from None

    def commit(self) -> dict:
        if self._closed:
            return _public_view(self.meta)
        try:
            if self.written != self.chunk_length:
                raise UploadError(400, "upload chunk was cut short before all bytes arrived")
            if not self._magic_checked:
                self._check_magic()
            new_offset = self.expected_offset + self.written
            now = _now_ts()
            self.meta["offset"] = new_offset
            self.meta["updated_ts"] = now
            self.meta["updated_at"] = _iso(now)
            if new_offset == self.meta["size"]:
                os.fsync(self._data_fd)
                os.close(self._data_fd)
                self._data_fd = -1
                result = _finalize(self.meta)
                self.meta["status"] = "completed"
                self.meta["completed_at"] = _iso(now)
                self.meta["result"] = result
            _write_meta_atomic(self.session_dir, self.meta)
            return _public_view(self.meta)
        finally:
            self._close_fds()

    def abort(self) -> None:
        if self._closed:
            return
        try:
            if self._data_fd >= 0:
                try:
                    os.ftruncate(self._data_fd, self.expected_offset)
                except OSError:
                    pass
        finally:
            self._close_fds()

    def _close_fds(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._data_fd >= 0:
            try:
                os.close(self._data_fd)
            except OSError:
                pass
            self._data_fd = -1
        if self._lock_fd >= 0:
            try:
                os.close(self._lock_fd)
            except OSError:
                pass
            self._lock_fd = -1


def begin_chunk(upload_id: str, expected_offset: int, chunk_length: int) -> ChunkWriter | dict:
    """Validate headers, lock the session, and open the staging file at
    ``expected_offset``. Returns a ``ChunkWriter``, or a completed view dict
    when an idempotent final confirmation hits an already-finished upload."""
    if expected_offset < 0:
        raise UploadError(400, "Upload-Offset must be a non-negative integer")
    if chunk_length < 0 or chunk_length > cfg.RESUMABLE_UPLOAD_MAX_CHUNK_BYTES:
        raise UploadError(
            413,
            f"Each upload chunk can be at most {human_size(cfg.RESUMABLE_UPLOAD_MAX_CHUNK_BYTES)}.",
            max_chunk_bytes=cfg.RESUMABLE_UPLOAD_MAX_CHUNK_BYTES,
        )

    session_dir = _session_dir(upload_id)
    lock_path = session_dir / "lock"
    lfd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        try:
            fcntl.flock(lfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            meta = _load_meta(session_dir)
            raise UploadError(
                409,
                "Another upload chunk is still finishing; syncing position.",
                code="busy",
                offset=meta.get("offset", 0),
                size=meta.get("size", 0),
            ) from None

        meta = _load_meta(session_dir)
        if meta.get("status") == "completed":
            if expected_offset == meta["size"] and chunk_length == 0:
                os.close(lfd)
                return _public_view(meta)
            raise UploadError(
                409,
                "This upload is already finished.",
                code="completed",
                offset=meta["size"],
                size=meta["size"],
                result=meta.get("result"),
            )

        current_offset = _reconcile_offset(meta)
        if expected_offset != current_offset:
            raise UploadError(
                409,
                "Upload position changed; resuming from the server's saved offset.",
                code="offset_mismatch",
                offset=current_offset,
                size=meta["size"],
            )
        if expected_offset + chunk_length > meta["size"]:
            raise UploadError(
                400,
                "Chunk goes past the declared file size.",
                offset=current_offset,
                size=meta["size"],
            )

        part_path = Path(meta["part_path"])
        if chunk_length > 0:
            _, total, free = _statvfs_path(part_path)
            reserve = disk_reserve(total)
            avail = max(0, free - reserve)
            if chunk_length > avail:
                raise UploadError(
                    507,
                    "Your server is almost out of space, so this upload had to pause. "
                    "Free up some space in Files and resume.",
                    code="disk_full",
                    needed_bytes=chunk_length,
                    available_bytes=avail,
                    reserve_bytes=reserve,
                )

        dfd = os.open(
            part_path,
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC,
            0o644,
        )
        try:
            os.ftruncate(dfd, expected_offset)
            os.lseek(dfd, expected_offset, os.SEEK_SET)
        except BaseException:
            os.close(dfd)
            raise
        return ChunkWriter(session_dir, lfd, dfd, meta, expected_offset, chunk_length)
    except BaseException:
        os.close(lfd)
        raise


def attach_from_file(root: str, raw_path: str | None, *, app: str = "loam-ui") -> dict:
    """Turn an existing visible file in Files (``vault`` or ``large``) into a
    chat attachment without downloading it through the browser.

    Files already in ``large`` or under ``vault/<attachments>`` are referenced
    directly in place (zero extra disk space). Other ``vault`` files (up to
    ``cfg.LARGE_FILE_THRESHOLD``) are copied into today's attachment folder so
    the broker's attachment allowlist stays tight.
    """
    if root not in ("vault", "large"):
        raise UploadError(400, "Attachments can only be picked from Your files or Large files.")
    try:
        fd, st, parts = files_api.open_file(root, raw_path)
    except files_api.FilesError as exc:
        raise UploadError(exc.status, exc.message, **exc.extra) from None
    try:
        name = parts[-1]
        mtype = cfg.attachment_type(name)
        if not mtype:
            ext = files_api._ext(name)
            raise UploadError(
                415,
                (f"Loam can't attach .{ext} files yet." if ext
                 else "This file needs an extension to be attached."),
                code="unsupported_type",
            )
        size = st.st_size
        if size > cfg.RESUMABLE_UPLOAD_MAX_BYTES:
            raise UploadError(
                413,
                f"This file is {human_size(size)}. Attachments can be up to "
                f"{human_size(cfg.RESUMABLE_UPLOAD_MAX_BYTES)} each.",
            )
        if root == "large":
            host = cfg.LARGE_FILES_ROOT.joinpath(*parts)
            return {
                "path": str(host),
                "name": name,
                "type": mtype,
                "size": size,
                "root": "large",
                "rel_path": "/".join(parts),
                "link": files_api.link("large", parts),
                "large": True,
            }
        # Vault file already inside ATTACHMENT_ROOT -> reference in place.
        if tuple(parts[:len(files_api.ATTACHMENT_PARTS)]) == files_api.ATTACHMENT_PARTS:
            host = cfg.VAULT.joinpath(*parts)
            return {
                "path": str(host),
                "name": name,
                "type": mtype,
                "size": size,
                "root": "vault",
                "rel_path": "/".join(parts),
                "link": files_api.link("vault", parts),
                "large": False,
            }
        # Vault file outside ATTACHMENT_ROOT: copy into today's attachment folder
        # (or Large files/Chats/ if somehow > LARGE_FILE_THRESHOLD).
        is_large = size > cfg.LARGE_FILE_THRESHOLD
        dest_root = "large" if is_large else "vault"
        dest_root_path = cfg.LARGE_FILES_ROOT if is_large else cfg.VAULT
        dest_dir = cfg.large_attachment_dir() if is_large else cfg.attachment_dir(app)
        rel_parts = list(dest_dir.relative_to(dest_root_path).parts)
        _check_room(dest_root_path, size)
        dfd = _mkdir_safe_chain(dest_root_path, rel_parts)
        try:
            tmp_name = f".loam-attach-{secrets.token_hex(6)}.tmp"
            tfd = os.open(tmp_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644, dir_fd=dfd)
            try:
                while True:
                    chunk = os.read(fd, CHUNK_SLICE)
                    if not chunk:
                        break
                    view = memoryview(chunk)
                    while view:
                        view = view[os.write(tfd, view):]
                os.fsync(tfd)
            except BaseException:
                os.close(tfd)
                try:
                    os.unlink(tmp_name, dir_fd=dfd)
                except OSError:
                    pass
                raise
            os.close(tfd)
            safe_name = cfg.sanitise_name(name)
            final_name = None
            try:
                for cand in _attachment_candidates(safe_name):
                    try:
                        os.link(tmp_name, cand, src_dir_fd=dfd, dst_dir_fd=dfd, follow_symlinks=False)
                        final_name = cand
                        break
                    except FileExistsError:
                        continue
            finally:
                try:
                    os.unlink(tmp_name, dir_fd=dfd)
                except OSError:
                    pass
            if final_name is None:
                raise UploadError(409, f"Too many files named like {safe_name}")
            try:
                os.fsync(dfd)
            except OSError:
                pass
        finally:
            os.close(dfd)
        final_parts = rel_parts + [final_name]
        final_host = dest_root_path.joinpath(*final_parts)
        return {
            "path": str(final_host),
            "name": final_name,
            "type": mtype,
            "size": size,
            "root": dest_root,
            "rel_path": "/".join(final_parts),
            "link": files_api.link(dest_root, final_parts),
            "large": is_large,
        }
    finally:
        os.close(fd)
