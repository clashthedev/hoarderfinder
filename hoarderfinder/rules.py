"""Classification rules: a registry of data-driven rules applied to inventory records."""
from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass, field
from typing import Callable, Optional

from .schema import DIR, F_ARTIFACT, F_CACHE_ROOT, F_EMPTY, FILE, ScanRecord

SAFE, REVIEW = "safe", "review"

DEFAULT_ARTIFACT_DIRS = {
    "node_modules": "Node dependencies (regenerable with npm install)",
    "__pycache__": "Python bytecode cache",
    ".pytest_cache": "pytest cache",
    ".mypy_cache": "mypy cache",
    ".gradle": "Gradle cache",
    ".tox": "tox environments",
}
VCS_DIRS = {".git", ".hg", ".svn"}


def _default_artifacts() -> dict:
    return dict(DEFAULT_ARTIFACT_DIRS)


@dataclass
class CustomRule:
    """A declarative user rule; every given condition must match."""
    name: str
    category: str
    reason: str = "Matched custom rule"
    safety: str = REVIEW
    extensions: tuple = ()
    name_glob: str = ""
    path_glob: str = ""
    min_mb: Optional[float] = None
    min_age_days: Optional[float] = None

    def matches(self, rec: ScanRecord, age_days: float) -> bool:
        base = os.path.basename(rec.path).lower()
        if self.extensions and os.path.splitext(base)[1] not in self.extensions:
            return False
        if self.name_glob and not fnmatch.fnmatch(base, self.name_glob.lower()):
            return False
        if self.path_glob and not fnmatch.fnmatch(rec.path, self.path_glob):
            return False
        if self.min_mb is not None and rec.size < self.min_mb * 1024 * 1024:
            return False
        if self.min_age_days is not None and age_days < self.min_age_days:
            return False
        return True


@dataclass
class RuleConfig:
    """Thresholds and lists the built-in rules read; all overridable from the config file."""
    large_mb: float = 500
    old_days: int = 180
    log_days: int = 30
    cache_days: int = 7
    installer_days: int = 30
    temp_ext: frozenset = frozenset({".tmp", ".temp", ".bak", ".old", ".swp", ".crdownload", ".part"})
    temp_names: frozenset = frozenset({"thumbs.db", ".ds_store", "desktop.ini"})
    log_ext: frozenset = frozenset({".log"})
    installer_ext: frozenset = frozenset({".exe", ".msi", ".dmg", ".pkg", ".deb", ".rpm", ".iso", ".apk"})
    artifact_dirs: dict = field(default_factory=_default_artifacts)
    disabled: frozenset = frozenset()  # rule names turned off
    duplicates: bool = True
    custom: tuple = ()


@dataclass(frozen=True)
class Rule:
    name: str
    category: str
    safety: str
    kind: str
    match: Callable[[ScanRecord, RuleConfig, float], Optional[str]]  # returns the reason or None


RULES: dict = {}  # name -> Rule, in evaluation order (first match wins)


def rule(name: str, category: str, safety: str, kind: str = FILE):
    def deco(fn):
        RULES[name] = Rule(name, category, safety, kind, fn)
        return fn
    return deco


def _name(rec: ScanRecord) -> str:
    return os.path.basename(rec.path)


@rule("artifact_dir", "Build/cache artifacts", SAFE, DIR)
def _artifact_dir(rec, cfg, age_days):
    return cfg.artifact_dirs.get(_name(rec)) if F_ARTIFACT in rec.flags else None


@rule("empty_dir", "Empty folders", SAFE, DIR)
def _empty_dir(rec, cfg, age_days):
    return "Empty folder" if F_EMPTY in rec.flags else None


@rule("temp", "Temporary files", SAFE)
def _temp(rec, cfg, age_days):
    fn = _name(rec)
    low, ext = fn.lower(), os.path.splitext(fn.lower())[1]
    if low in cfg.temp_names or ext in cfg.temp_ext or fn.endswith("~"):
        return "Temporary/backup file"


@rule("old_logs", "Old logs", SAFE)
def _old_logs(rec, cfg, age_days):
    if os.path.splitext(_name(rec).lower())[1] in cfg.log_ext and age_days > cfg.log_days:
        return f"Log not modified for {int(age_days)} days"


@rule("cache", "Cache", SAFE)
def _cache(rec, cfg, age_days):
    if F_CACHE_ROOT in rec.flags and age_days > cfg.cache_days:
        return "Older cache/temp file"


@rule("installers", "Downloaded installers", REVIEW)
def _installers(rec, cfg, age_days):
    if os.path.splitext(_name(rec).lower())[1] in cfg.installer_ext and age_days > cfg.installer_days \
            and "download" in rec.path.lower():
        return "Installer/disk image in Downloads"


@rule("large", "Large files", REVIEW)
def _large(rec, cfg, age_days):
    if rec.size >= cfg.large_mb * 1024 * 1024:
        return f"Larger than {cfg.large_mb:g} MB"


@rule("empty_files", "Empty files", REVIEW)
def _empty_files(rec, cfg, age_days):
    return "Zero-byte file" if rec.size == 0 else None


@rule("old_downloads", "Old downloads", REVIEW)
def _old_downloads(rec, cfg, age_days):
    if age_days > cfg.old_days and "download" in rec.path.lower():
        return f"Not modified for {int(age_days)} days"


def classify_record(rec: ScanRecord, cfg: RuleConfig, now: float):
    """Return an Item for the first matching rule, or None."""
    from .scanner import Item  # late import: Item lives with the public API
    age_days = (now - rec.mtime) / 86400
    for r in RULES.values():
        if r.name in cfg.disabled or r.kind != rec.kind:
            continue
        reason = r.match(rec, cfg, age_days)
        if reason:
            return Item(rec.path, rec.size, r.category, reason, r.safety)
    if rec.kind == FILE:
        for c in cfg.custom:
            if c.name not in cfg.disabled and c.matches(rec, age_days):
                return Item(rec.path, rec.size, c.category, c.reason, c.safety)
    return None


def classify(records, cfg: Optional[RuleConfig] = None, now: Optional[float] = None) -> list:
    """Classify inventory records without touching the filesystem (so it can be re-run on stored scans)."""
    import time
    cfg = cfg or RuleConfig()
    now = now or time.time()
    items: dict = {}
    for rec in records:
        it = classify_record(rec, cfg, now)
        if it and it.path not in items:
            items[it.path] = it
    if cfg.duplicates and "duplicates" not in cfg.disabled:
        from .scanner import Item
        groups: dict = {}
        for rec in records:
            if rec.kind == FILE and rec.hash and rec.size > 0:
                groups.setdefault((rec.size, rec.hash), []).append(rec)
        for (size, _), same in groups.items():
            if len(same) < 2:
                continue
            same.sort(key=lambda r: (r.mtime, r.path))
            for dup in same[1:]:
                if dup.path not in items:
                    items[dup.path] = Item(dup.path, size, "Duplicates",
                                           f"Identical copy of {same[0].path}", REVIEW)
    return list(items.values())
