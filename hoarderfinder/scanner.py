"""Scan the filesystem: inventory every file, then classify with data-driven rules."""
from __future__ import annotations

import fnmatch
import hashlib
import os
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Iterator, Optional

from .config import Config
from .control import ScanCancelled, ScanControl
from .rules import REVIEW, SAFE, VCS_DIRS, RuleConfig, classify, classify_record  # noqa: F401
from .schema import (CANCELLED, COMPLETE, DIR, F_ARTIFACT, F_CACHE_ROOT, F_EMPTY, FILE, ScanRecord,
                     ScanResult, default_device_id)

# Kept for backwards compatibility; the rules read these from RuleConfig defaults.
_DEFAULTS = RuleConfig()
ARTIFACT_DIRS = _DEFAULTS.artifact_dirs
TEMP_EXT, TEMP_NAMES, LOG_EXT, INSTALLER_EXT = (
    _DEFAULTS.temp_ext, _DEFAULTS.temp_names, _DEFAULTS.log_ext, _DEFAULTS.installer_ext)


@dataclass
class Item:
    path: str
    size: int
    category: str
    reason: str
    safety: str  # SAFE or REVIEW
    needs_admin: bool = False  # parent folder not writable by current user
    last_used: float | None = None
    last_app: str | None = None
    source_url: str | None = None
    git_state: str | None = None
    score: int = 0  # 0-100, higher = safer to delete
    hints: list = field(default_factory=list)
    remote: str | None = None  # ADB serial when the item lives on an Android device

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def protected_roots() -> list[Path]:
    """Locations that must never be deleted from."""
    if sys.platform == "win32":
        base = [os.environ.get("SystemRoot", r"C:\Windows"),
                os.environ.get("ProgramFiles", r"C:\Program Files"),
                os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")]
    else:
        base = ["/bin", "/sbin", "/usr", "/etc", "/boot", "/lib", "/lib64", "/dev",
                "/proc", "/sys", "/System", "/Library", "/Applications", "/var/lib",
                "/system", "/vendor", "/apex", "/product"]
        if os.environ.get("PREFIX"):  # Termux
            base.append(os.environ["PREFIX"])
    return [Path(p) for p in base]


def is_protected(path: str | Path) -> bool:
    p = Path(os.path.abspath(path))
    if p == Path(p.anchor) or p == Path.home() or ".hoarderfinder" in p.parts:
        return True
    return any(p == r or r in p.parents for r in protected_roots())


def dir_size(path: str, control: Optional[ScanControl] = None) -> int:
    total = 0
    for root, _, files in os.walk(path, onerror=lambda e: None):
        for f in files:
            if control:
                control.throttle_file()
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total


def is_android() -> bool:
    return "ANDROID_ROOT" in os.environ or "com.termux" in os.environ.get("PREFIX", "")


def default_roots() -> list[str]:
    home = Path.home()
    roots = [str(home / d) for d in ("Downloads", "Desktop", "Documents", ".cache")]
    if is_android():
        shared = "/storage/emulated/0"
        roots += [f"{shared}/{d}" for d in ("Download", "DCIM/.thumbnails", "Pictures", "Movies", "Documents")]
    roots.append(tempfile.gettempdir())
    return [r for r in roots if os.path.isdir(r)]


def _is_cache_root(root: str) -> bool:
    low = root.lower()
    return (os.sep + ".cache") in low or "cache" in os.path.basename(low) \
        or os.path.abspath(root) == os.path.abspath(tempfile.gettempdir())


def _classify(full, fn, st, cache_root, large_mb, old_days, now, add) -> None:
    """Classify a single file stat; shared with the Android and rclone scanners."""
    rec = ScanRecord(full, st.st_size, st.st_mtime, flags=[F_CACHE_ROOT] if cache_root else [])
    it = classify_record(rec, RuleConfig(large_mb=large_mb, old_days=old_days), now)
    if it:
        add(it)


# ---- inventory ----------------------------------------------------------------------------

def _rel_parts(root: str, path: str) -> tuple:
    rel = os.path.relpath(path, root)
    return () if rel == "." else tuple(rel.split(os.sep))


def inventory(
    roots: Iterable[str],
    cfg: Optional[RuleConfig] = None,
    *,
    source_id: str = "local",
    device_id: str = "",
    control: Optional[ScanControl] = None,
    cursor: Optional[dict] = None,
    on_dir: Optional[Callable[[str], None]] = None,
    checkpoint: Optional[Callable[[dict], None]] = None,
) -> Iterator[ScanRecord]:
    """Yield a ScanRecord for every file plus flagged directories (artifact/empty); no classification.

    The walk is deterministic (sorted, pre-order). `checkpoint` receives a cursor after each fully
    processed directory; passing it back as `cursor` skips everything already done.
    """
    cfg = cfg or RuleConfig()
    control = control or ScanControl()
    roots = [os.path.abspath(r) for r in roots]
    start_root = cursor["root"] if cursor else 0
    done = tuple(cursor["parts"]) if cursor else None

    for ri, root in enumerate(roots):
        if ri < start_root:
            continue
        resume = done if ri == start_root else None
        cache_root = _is_cache_root(root)
        flags = [F_CACHE_ROOT] if cache_root else []
        for dirpath, dirnames, filenames in os.walk(root, onerror=lambda e: None):
            control.check()
            dirnames.sort()
            filenames.sort()
            parts = _rel_parts(root, dirpath)
            skip_self = resume is not None and parts <= resume
            if on_dir and not skip_self:
                on_dir(dirpath)
            keep, had_artifact = [], False
            for d in dirnames:
                full = os.path.join(dirpath, d)
                if os.path.islink(full):
                    continue
                if d in VCS_DIRS:
                    had_artifact = True  # never look inside, never call the parent empty
                    continue
                if d in cfg.artifact_dirs:
                    had_artifact = True
                    if not skip_self:
                        control.throttle_file()
                        yield ScanRecord(full, dir_size(full, control), _mtime(full), DIR,
                                         device_id, source_id, flags=[F_ARTIFACT])
                    continue  # don't descend
                child = parts + (d,)
                if resume is not None and child < resume and resume[:len(child)] != child:
                    continue  # whole subtree finished before the checkpoint
                keep.append(d)
            dirnames[:] = keep
            if not skip_self:
                if not keep and not had_artifact and not filenames and dirpath != root:
                    yield ScanRecord(dirpath, 0, _mtime(dirpath), DIR, device_id, source_id, flags=[F_EMPTY])
                for fn in filenames:
                    control.throttle_file()
                    full = os.path.join(dirpath, fn)
                    try:
                        st = os.lstat(full)
                    except OSError:
                        continue
                    if not os.path.isfile(full) or os.path.islink(full):
                        continue
                    yield ScanRecord(full, st.st_size, st.st_mtime, FILE, device_id, source_id, flags=list(flags))
            if checkpoint and not skip_self:
                checkpoint({"root": ri, "parts": list(parts)})


def _mtime(path: str) -> float:
    try:
        return os.lstat(path).st_mtime
    except OSError:
        return 0.0


# ---- hashing for duplicate detection ------------------------------------------------------

def _hash(path: str, limit: Optional[int] = None, control: Optional[ScanControl] = None) -> Optional[str]:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            if limit:
                data = f.read(limit)
                if control:
                    control.throttle_bytes(len(data))
                h.update(data)
            else:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    if control:
                        control.throttle_bytes(len(chunk))
                    h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


def hash_duplicates(
    records: list,
    *,
    control: Optional[ScanControl] = None,
    cache_get: Optional[Callable[[ScanRecord], Optional[str]]] = None,
    on_hashed: Optional[Callable[[ScanRecord], None]] = None,
    progress: Optional[Callable[[str], None]] = None,
    on_progress: Optional[Callable[[Optional[str], int, int], None]] = None,
) -> None:
    """Fill `record.hash` for files that share their size with another file (cheap prefix hash first)."""
    control = control or ScanControl()
    by_size: dict = {}
    for r in records:
        if r.kind == FILE and r.size > 0:
            by_size.setdefault(r.size, []).append(r)
    groups = [group for group in by_size.values() if len(group) > 1]
    total = sum(len(group) for group in groups)
    processed = 0
    if on_progress and total:
        on_progress(None, processed, total)
    for group in groups:
        quick: dict = {}
        for r in group:
            control.check()
            h = _hash(r.path, 4096, control)
            if h:
                quick.setdefault(h, []).append(r)
            processed += 1
            if on_progress:
                on_progress(r.path, processed, total)
        for same_prefix in quick.values():
            if len(same_prefix) < 2:
                continue
            for r in same_prefix:
                if r.hash:
                    continue
                control.check()
                r.hash = cache_get(r) if cache_get else None
                if not r.hash:
                    if progress:
                        progress(r.path)
                    r.hash = _hash(r.path, None, control)
                if r.hash and on_hashed:
                    on_hashed(r)


# ---- orchestration ------------------------------------------------------------------------

_FLUSH_EVERY = 1000


def run_scan(
    roots: Iterable[str],
    cfg: Optional[RuleConfig] = None,
    *,
    control: Optional[ScanControl] = None,
    store=None,
    resume: Optional[int] = None,
    source_id: str = "local",
    device_id: Optional[str] = None,
    progress: Optional[Callable[[str], None]] = None,
    on_progress: Optional[Callable[[str, Optional[str], int, Optional[int]], None]] = None,
) -> ScanResult:
    """Inventory (and hash duplicate candidates) into a ScanResult; cancellable and resumable.

    With a `store`, progress is checkpointed so a cancelled or interrupted scan can be continued by
    passing its id as `resume`; unchanged files reuse cached hashes (keyed by path, size, mtime).
    """
    cfg = cfg or RuleConfig()
    control = control or ScanControl()
    device_id = device_id or default_device_id()
    records: list = []
    cursor: Optional[dict] = None
    scan_id = None
    started = time.time()
    if resume is not None:
        if store is None:
            raise ValueError("resume requires a state store")
        info = store.get_scan(resume)
        if not info:
            raise KeyError(f"no scan with id {resume}")
        if info.status == COMPLETE:
            raise ValueError(f"scan {resume} is already complete")
        scan_id, roots, cursor = info.id, info.roots, info.cursor
        source_id, device_id, started = info.source_id, info.device_id, info.started
        records = store.load_records(scan_id)
    roots = [os.path.abspath(r) for r in roots]
    if store is not None and scan_id is None:
        scan_id = store.start_scan(source_id, device_id, roots, started)

    inventory_files = sum(rec.kind == FILE for rec in records)

    def report(phase: str, path: Optional[str], processed: int, total: Optional[int]) -> None:
        if on_progress:
            on_progress(phase, path, processed, total)

    def directory_progress(path: str) -> None:
        if progress:
            progress(path)
        report("inventory", path, inventory_files, None)

    pending: list = []
    cp: dict = {"cursor": cursor}

    def flush() -> None:
        if store is not None and (pending or cp.get("dirty")):
            store.save_progress(scan_id, pending, cp["cursor"])
            pending.clear()
            cp["dirty"] = False

    def on_checkpoint(c: dict) -> None:
        cp["cursor"], cp["dirty"] = c, True
        if len(pending) >= _FLUSH_EVERY:
            flush()

    def cache_get(r: ScanRecord) -> Optional[str]:
        return store.cache_get(source_id, r.path, r.size, r.mtime) if store is not None else None

    status = COMPLETE
    try:
        report("inventory", None, inventory_files, None)
        if not (cursor and cursor.get("inventory_done")):
            for rec in inventory(roots, cfg, source_id=source_id, device_id=device_id, control=control,
                                 cursor=cursor, on_dir=directory_progress, checkpoint=on_checkpoint):
                records.append(rec)
                pending.append(rec)
                if rec.kind == FILE:
                    inventory_files += 1
                    report("inventory", rec.path, inventory_files, None)
            cp["cursor"], cp["dirty"] = {"inventory_done": True}, True
            report("inventory", None, inventory_files, inventory_files)
        if cfg.duplicates and "duplicates" not in cfg.disabled:
            hashed: list = []

            def on_hashed(r: ScanRecord) -> None:
                hashed.append(r)
                pending.append(r)  # persists the hash with the record
                if len(hashed) >= 200:
                    flush()
                    if store is not None:
                        store.cache_put(source_id, hashed)
                    hashed.clear()
            try:
                hash_duplicates(records, control=control, cache_get=cache_get, on_hashed=on_hashed,
                                progress=progress,
                                on_progress=lambda path, done, total: report("hashing", path, done, total))
            finally:
                if store is not None:
                    store.cache_put(source_id, hashed)
    except ScanCancelled:
        status = CANCELLED
    finally:
        flush()

    result = ScanResult(source_id=source_id, device_id=device_id, roots=roots, started=started,
                        finished=time.time(), status=status, records=records, scan_id=scan_id)
    if store is not None:
        flagged = classify(records, cfg)
        store.finish_scan(scan_id, status, len(flagged), sum(i.size for i in flagged), cp["cursor"])
    return result


def local_items(result_or_records, cfg: Optional[RuleConfig] = None, *, now: Optional[float] = None,
                excludes: Iterable[str] = ()) -> list:
    """Classify and apply local-only policy: protected paths, admin requirement, excludes."""
    records = getattr(result_or_records, "records", result_or_records)
    excludes = list(excludes)
    items = []
    for it in classify(records, cfg, now):
        if is_protected(it.path) or any(fnmatch.fnmatch(it.path, g) for g in excludes):
            continue
        it.needs_admin = not os.access(os.path.dirname(it.path) or ".", os.W_OK | os.X_OK)
        items.append(it)
    return sorted(items, key=lambda i: i.size, reverse=True)


def scan(
    roots: Iterable[str],
    *,
    large_mb: Optional[float] = None,
    old_days: Optional[int] = None,
    duplicates: Optional[bool] = None,
    now: Optional[float] = None,
    progress: Optional[Callable[[str], None]] = None,
    config: Optional[Config] = None,
    control: Optional[ScanControl] = None,
    store=None,
    resume: Optional[int] = None,
) -> list:
    """Scan local folders and return classified Items (the original high-level API)."""
    from .config import with_overrides
    cfg = with_overrides((config.rules if config else RuleConfig()), large_mb=large_mb,
                         old_days=old_days, duplicates=duplicates)
    result = run_scan(roots, cfg, control=control, store=store, resume=resume, progress=progress)
    return local_items(result, cfg, now=now, excludes=config.excludes if config else ())
