"""Android support through ADB: scan and clean a USB/Wi-Fi connected device from the desktop.

Only the shared-storage area (/sdcard, /storage/...) is ever touched.
"""
from __future__ import annotations

import os
import posixpath
import shlex
import subprocess
import time
import uuid
from types import SimpleNamespace

from . import audit
from .deleter import Result
from .scanner import REVIEW, Item, _classify

DEFAULT_ROOTS = ["/sdcard/Download", "/sdcard/DCIM", "/sdcard/Pictures", "/sdcard/Movies",
                 "/sdcard/Documents", "/sdcard/WhatsApp", "/sdcard/Android/media"]
QUARANTINE = "/sdcard/.hoarderfinder_quarantine"
ALLOWED = ("/sdcard/", "/storage/emulated/", "/storage/self/")


class AdbError(RuntimeError):
    pass


def _adb(serial: str | None, *args: str, timeout: int = 600) -> str:
    cmd = ["adb", *(["-s", serial] if serial else []), *args]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise AdbError("adb not found: install Android platform-tools and add it to PATH") from None
    if r.returncode != 0:
        raise AdbError((r.stderr or r.stdout).strip() or f"adb failed: {' '.join(args)}")
    return r.stdout


def _sh(serial, command: str) -> str:
    return _adb(serial, "shell", command)


def devices() -> list[str]:
    out = _adb(None, "devices").splitlines()[1:]
    return [l.split()[0] for l in out if l.strip().endswith("device")]


def resolve_serial(serial: str | None) -> str:
    devs = devices()
    if serial:
        if serial not in devs:
            raise AdbError(f"Device {serial} not found/authorized (found: {devs or 'none'})")
        return serial
    if len(devs) != 1:
        raise AdbError("No authorized device found" if not devs else
                       f"Multiple devices connected; specify a serial: {', '.join(devs)}")
    return devs[0]


def is_allowed(path: str) -> bool:
    p = posixpath.normpath(path)
    return ".." not in path.split("/") and p.startswith(ALLOWED) and not p.startswith(QUARANTINE)


def scan(serial: str | None = None, roots=None, *, large_mb: int = 500, old_days: int = 180,
         duplicates: bool = True, now: float | None = None) -> list[Item]:
    serial = resolve_serial(serial)
    now = now or time.time()
    roots = [r for r in (roots or DEFAULT_ROOTS) if is_allowed(r.rstrip("/") + "/")]
    items: dict[str, Item] = {}
    by_size: dict[int, list[str]] = {}
    mtimes: dict[str, float] = {}

    def add(it: Item) -> None:
        if it.path not in items and is_allowed(it.path):
            it.remote = serial
            items[it.path] = it

    for root in roots:
        try:
            out = _sh(serial, f"find {shlex.quote(root)} -type f -exec stat -c '%s|%Y|%n' {{}} +")
        except AdbError:
            continue  # folder missing or unreadable
        for line in out.splitlines():
            try:
                size, mtime, path = line.split("|", 2)
                st = SimpleNamespace(st_size=int(size), st_mtime=float(mtime))
            except ValueError:
                continue
            low = path.lower()
            cache = "/cache/" in low or "/.thumbnails/" in low or "/.trash" in low
            mtimes[path] = st.st_mtime
            _classify(path, posixpath.basename(path), st, cache, large_mb, old_days, now, add)
            if path in items and items[path].category == "Cache":
                items[path].reason = "Thumbnail/cache on device"
            if duplicates and st.st_size > 0:
                by_size.setdefault(st.st_size, []).append(path)

    if duplicates:
        for it in _duplicates(serial, by_size, mtimes):
            add(it)
    for it in items.values():
        it.last_used = mtimes.get(it.path, now)
    return sorted(items.values(), key=lambda i: i.size, reverse=True)


def _duplicates(serial, by_size, mtimes):
    for size, paths in by_size.items():
        if len(paths) < 2:
            continue
        sums: dict[str, list[str]] = {}
        for i in range(0, len(paths), 40):
            chunk = paths[i:i + 40]
            out = _sh(serial, "sha1sum " + " ".join(shlex.quote(p) for p in chunk))
            for line in out.splitlines():
                h, _, p = line.partition("  ")
                if p:
                    sums.setdefault(h, []).append(p)
        for same in sums.values():
            same.sort(key=lambda path: (mtimes.get(path, float("inf")), path))
            for dup in same[1:]:
                yield Item(dup, size, "Duplicates", f"Identical copy of {same[0]}", REVIEW)


def delete(items, serial: str, *, mode: str = "quarantine") -> Result:
    """Delete on the device. 'trash' isn't available on Android, so it maps to quarantine."""
    from . import quarantine as q
    audit.require_writable()
    res = Result()
    for it in items:
        p = it.path
        try:
            if not is_allowed(p):
                raise PermissionError("Protected path")
            if mode == "permanent":
                _sh(serial, f"rm -rf -- {shlex.quote(p)}")
            else:
                eid = uuid.uuid4().hex[:8]
                dest = f"{QUARANTINE}/{eid}"
                _sh(serial, f"mkdir -p {shlex.quote(dest)} && mv -- {shlex.quote(p)} {shlex.quote(dest + '/')}")
                q.record(eid, p, f"{dest}/{posixpath.basename(p)}", it.size, adb=serial)
            audit.log("delete", p, backend=f"adb:{serial}", mode=mode, size=it.size)
            res.freed += it.size
            res.deleted.append(p)
        except Exception as e:
            audit.log("delete", p, backend=f"adb:{serial}", mode=mode, size=it.size, ok=False, error=str(e))
            res.errors.append((p, str(e)))
    return res


def move_back(serial: str, stored: str, orig: str) -> None:
    exists = _sh(serial, f"test -e {shlex.quote(orig)} && echo yes || true").strip()
    if exists:
        raise FileExistsError(f"Already exists: {orig}")
    _sh(serial, f"mkdir -p {shlex.quote(posixpath.dirname(orig))} && mv -- {shlex.quote(stored)} {shlex.quote(orig)}"
                f" && rmdir {shlex.quote(posixpath.dirname(stored))}")


def remove_stored(serial: str, stored: str) -> None:
    _sh(serial, f"rm -rf -- {shlex.quote(posixpath.dirname(stored))}")
