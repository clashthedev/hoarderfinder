"""Cloud / NAS / remote storage through rclone (S3, Azure, GDrive, OneDrive, Dropbox, SFTP, SMB, WebDAV, ...).

Configure a remote once with `rclone config`, then: hoarderfinder --remote mynas:share/folder
Listing returns server-side hashes, so duplicates are found without downloading anything.
"""
from __future__ import annotations

import json
import posixpath
import subprocess
import time
import uuid
from datetime import datetime

from . import audit
from .deleter import Result
from .scanner import REVIEW, Item, _classify

QDIR = ".hoarderfinder_quarantine"
HASH_PREFERENCE = ("sha1", "md5", "sha256", "crc32", "quickxorhash", "dropbox", "whirlpool")


class RcloneError(RuntimeError):
    pass


def _rclone(*args: str, timeout: int = 3600) -> str:
    try:
        r = subprocess.run(["rclone", *args], capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise RcloneError("rclone not found: install it from https://rclone.org and configure a remote with 'rclone config'") from None
    if r.returncode != 0:
        raise RcloneError((r.stderr or r.stdout).strip() or f"rclone failed: {' '.join(args)}")
    return r.stdout


def split(remote: str) -> tuple[str, str]:
    """'name:some/path' -> ('name:', 'some/path'). Local paths are rejected: use the normal scan."""
    if ":" not in remote or len(remote.split(":", 1)[0]) <= 1:
        raise RcloneError(f"Invalid remote: {remote!r} (expected name:path)")
    name, path = remote.split(":", 1)
    return name + ":", path.strip("/")


def join(base: str, rel: str) -> str:
    name, path = split(base)
    return name + posixpath.join(path, rel) if path else name + rel


def _mtime(s: str) -> float:
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception:
        return time.time()


def scan(remote: str, *, large_mb: int = 500, old_days: int = 180, duplicates: bool = True,
         now: float | None = None) -> list[Item]:
    from types import SimpleNamespace
    now = now or time.time()
    out = _rclone("lsjson", "-R", "--files-only", "--hash", "--fast-list", remote.rstrip("/"))
    try:
        entries = json.loads(out or "[]")
    except json.JSONDecodeError as e:
        raise RcloneError(f"Invalid rclone output: {e}") from None
    items: dict[str, Item] = {}
    mtimes: dict[str, float] = {}
    by_hash: dict[tuple, list[str]] = {}
    sizes: dict[str, int] = {}

    def add(it: Item) -> None:
        it.remote = f"rclone:{remote}"
        items.setdefault(it.path, it)

    for e in entries:
        rel, size = e["Path"], e.get("Size", -1)
        if size < 0 or rel.split("/")[0] == QDIR or f"/{QDIR}/" in rel:
            continue
        full = join(remote, rel)
        mt = _mtime(e.get("ModTime", ""))
        mtimes[full], sizes[full] = mt, size
        low = rel.lower()
        cache = "/cache/" in "/" + low or "/.thumbnails/" in "/" + low or "/.trash" in "/" + low
        _classify(full, posixpath.basename(rel), SimpleNamespace(st_size=size, st_mtime=mt), cache,
                  large_mb, old_days, now, add)
        if duplicates and size > 0:
            for h in HASH_PREFERENCE:
                if e.get("Hashes", {}).get(h):
                    by_hash.setdefault((size, h, e["Hashes"][h]), []).append(full)
                    break
    if duplicates:
        for (size, _, _), paths in by_hash.items():
            if len(paths) > 1:
                paths.sort(key=lambda p: (mtimes[p], p))
                for dup in paths[1:]:
                    add(Item(dup, size, "Duplicates", f"Identical copy of {paths[0]}", REVIEW))
    for it in items.values():
        it.last_used = mtimes.get(it.path, now)
    return sorted(items.values(), key=lambda i: i.size, reverse=True)


def delete(items, remote: str, *, mode: str = "quarantine") -> Result:
    """Delete on the remote. Only paths under the scanned `remote` are allowed. 'trash' maps to quarantine."""
    from . import quarantine as q
    audit.require_writable()
    res = Result()
    base_name, base_path = split(remote)
    for it in items:
        p = it.path
        try:
            name, path = split(p)
            if name != base_name or not (not base_path or path == base_path or path.startswith(base_path + "/")) \
                    or ".." in path.split("/") or f"{QDIR}/" in path:
                raise PermissionError("Protected path")
            if mode == "permanent":
                _rclone("deletefile", p)
            else:
                eid = uuid.uuid4().hex[:8]
                stored = join(remote, f"{QDIR}/{eid}/{posixpath.basename(path)}")
                _rclone("moveto", p, stored)
                q.record(eid, p, stored, it.size, rclone=True)
            audit.log("delete", p, backend=f"rclone:{base_name}", mode=mode, size=it.size)
            res.freed += it.size
            res.deleted.append(p)
        except Exception as e:
            audit.log("delete", p, backend=f"rclone:{base_name}", mode=mode, size=it.size, ok=False, error=str(e))
            res.errors.append((p, str(e)))
    return res


def move_back(stored: str, orig: str) -> None:
    try:
        taken = bool(_rclone("lsf", orig).strip())
    except RcloneError:
        taken = False  # rclone errors out when the path doesn't exist
    if taken:
        raise FileExistsError(f"Already exists: {orig}")
    _rclone("moveto", stored, orig)


def remove_stored(stored: str) -> None:
    _rclone("purge", stored.rsplit("/", 1)[0])
