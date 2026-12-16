"""Scan the filesystem and classify deletable files."""
from __future__ import annotations

import hashlib
import os
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Iterator

SAFE, REVIEW = "safe", "review"

# Directory names that are regenerable build/cache artifacts.
ARTIFACT_DIRS = {
    "node_modules": "Dipendenze Node (rigenerabili con npm install)",
    "__pycache__": "Cache bytecode Python",
    ".pytest_cache": "Cache pytest",
    ".mypy_cache": "Cache mypy",
    ".gradle": "Cache Gradle",
    ".tox": "Ambienti tox",
}
VCS_DIRS = {".git", ".hg", ".svn"}
TEMP_EXT = {".tmp", ".temp", ".bak", ".old", ".swp", ".crdownload", ".part"}
TEMP_NAMES = {"thumbs.db", ".ds_store", "desktop.ini"}
LOG_EXT = {".log"}
INSTALLER_EXT = {".exe", ".msi", ".dmg", ".pkg", ".deb", ".rpm", ".iso", ".apk"}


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
    if p == Path(p.anchor) or p == Path.home() or ".cleanfinder" in p.parts:
        return True
    return any(p == r or r in p.parents for r in protected_roots())


def dir_size(path: str) -> int:
    total = 0
    for root, _, files in os.walk(path, onerror=lambda e: None):
        for f in files:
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


def scan(
    roots: Iterable[str],
    *,
    large_mb: int = 500,
    old_days: int = 180,
    duplicates: bool = True,
    now: float | None = None,
    progress: Callable[[str], None] | None = None,
) -> list[Item]:
    now = now or time.time()
    items: dict[str, Item] = {}
    by_size: dict[int, list[str]] = {}
    roots = [os.path.abspath(r) for r in roots]

    def add(it: Item) -> None:
        if it.path not in items and not is_protected(it.path):
            it.needs_admin = not os.access(os.path.dirname(it.path) or ".", os.W_OK | os.X_OK)
            items[it.path] = it

    for root in roots:
        cache_root = _is_cache_root(root)
        for dirpath, dirnames, filenames in os.walk(root, onerror=lambda e: None):
            if progress:
                progress(dirpath)
            keep, had_artifact = [], False
            for d in dirnames:
                full = os.path.join(dirpath, d)
                if os.path.islink(full):
                    continue
                if d in VCS_DIRS:
                    had_artifact = True  # never look inside, never call the parent empty
                    continue
                if d in ARTIFACT_DIRS:
                    add(Item(full, dir_size(full), "Artefatti di build/cache",
                             ARTIFACT_DIRS[d], SAFE))
                    had_artifact = True
                    continue  # don't descend
                keep.append(d)
            dirnames[:] = keep
            if not keep and not had_artifact and not filenames and dirpath != root:
                add(Item(dirpath, 0, "Cartelle vuote", "Cartella vuota", SAFE))
            for fn in filenames:
                full = os.path.join(dirpath, fn)
                try:
                    st = os.lstat(full)
                except OSError:
                    continue
                if not os.path.isfile(full) or os.path.islink(full):
                    continue
                _classify(full, fn, st, cache_root, large_mb, old_days, now, add)
                if duplicates and st.st_size > 0:
                    by_size.setdefault(st.st_size, []).append(full)

    if duplicates:
        for it in _find_duplicates(by_size, progress):
            add(it)
    return sorted(items.values(), key=lambda i: i.size, reverse=True)


def _is_cache_root(root: str) -> bool:
    low = root.lower()
    return (os.sep + ".cache") in low or "cache" in os.path.basename(low) \
        or os.path.abspath(root) == os.path.abspath(tempfile.gettempdir())


def _classify(full, fn, st, cache_root, large_mb, old_days, now, add) -> None:
    low, ext = fn.lower(), os.path.splitext(fn.lower())[1]
    age_days = (now - st.st_mtime) / 86400
    if low in TEMP_NAMES or ext in TEMP_EXT or fn.endswith("~"):
        add(Item(full, st.st_size, "File temporanei", "File temporaneo/backup", SAFE))
    elif ext in LOG_EXT and age_days > 30:
        add(Item(full, st.st_size, "Log vecchi", f"Log non modificato da {int(age_days)} giorni", SAFE))
    elif cache_root and age_days > 7:
        add(Item(full, st.st_size, "Cache", "File di cache/temp non recente", SAFE))
    elif ext in INSTALLER_EXT and age_days > 30 and "download" in full.lower():
        add(Item(full, st.st_size, "Installer scaricati", "Installer/immagine disco in Downloads", REVIEW))
    elif st.st_size >= large_mb * 1024 * 1024:
        add(Item(full, st.st_size, "File grandi", f"Più di {large_mb} MB", REVIEW))
    elif st.st_size == 0:
        add(Item(full, 0, "File vuoti", "File di 0 byte", REVIEW))
    elif age_days > old_days and "download" in full.lower():
        add(Item(full, st.st_size, "Download vecchi", f"Non modificato da {int(age_days)} giorni", REVIEW))


def _hash(path: str, limit: int | None = None) -> str | None:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            if limit:
                h.update(f.read(limit))
            else:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


def _find_duplicates(by_size, progress) -> Iterator[Item]:
    """Yield all but the oldest copy of each duplicate group."""
    for size, paths in by_size.items():
        if len(paths) < 2:
            continue
        quick: dict[str, list[str]] = {}
        for p in paths:
            h = _hash(p, 4096)
            if h:
                quick.setdefault(h, []).append(p)
        for group in quick.values():
            if len(group) < 2:
                continue
            full: dict[str, list[str]] = {}
            for p in group:
                if progress:
                    progress(p)
                h = _hash(p)
                if h:
                    full.setdefault(h, []).append(p)
            for same in full.values():
                if len(same) < 2:
                    continue
                same.sort(key=lambda p: (os.path.getmtime(p), p))
                for dup in same[1:]:
                    yield Item(dup, size, "Duplicati", f"Copia identica di {same[0]}", REVIEW)
