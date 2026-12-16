"""Provenance & usage insights: who used a file last, where it came from, can it be regenerated."""
from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime
from functools import lru_cache
from pathlib import Path


def _ts(s: str | None) -> float | None:
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


@lru_cache(maxsize=1)
def _linux_recent() -> dict[str, tuple[str | None, float | None]]:
    """path -> (last app, last visited) from the freedesktop recently-used.xbel."""
    out: dict[str, tuple[str | None, float | None]] = {}
    base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    try:
        root = ET.parse(base / "recently-used.xbel").getroot()
    except Exception:
        return out
    for bm in root.iter("bookmark"):
        href = bm.get("href", "")
        if not href.startswith("file://"):
            continue
        path = urllib.parse.unquote(href[7:])
        apps = [(a.get("name"), _ts(a.get("modified"))) for a in bm.iter() if a.tag.endswith("application")]
        apps = [a for a in apps if a[0]]
        app, when = max(apps, key=lambda a: a[1] or 0) if apps else (None, None)
        out[path] = (app, when or _ts(bm.get("visited")) or _ts(bm.get("modified")))
    return out


@lru_cache(maxsize=1)
def _windows_recent() -> dict[str, float]:
    """basename -> time of the Recent\\*.lnk shortcut (Windows creates one when a file is opened)."""
    out: dict[str, float] = {}
    d = Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Recent"
    try:
        for e in os.scandir(d):
            if e.name.lower().endswith(".lnk"):
                out[e.name[:-4].lower()] = e.stat().st_mtime
    except OSError:
        pass
    return out


def _mdls(path: str) -> dict:
    try:
        r = subprocess.run(["mdls", "-name", "kMDItemLastUsedDate", "-name", "kMDItemWhereFroms", path],
                           capture_output=True, text=True, timeout=5)
    except Exception:
        return {}
    res = {}
    for line in r.stdout.splitlines():
        if line.startswith("kMDItemLastUsedDate") and "(null)" not in line:
            res["used"] = _ts(line.split("=", 1)[1].strip().replace(" +0000", "+00:00").replace(" ", "T", 1))
        elif line.strip().startswith('"') and "url" not in res:
            res["url"] = line.strip().strip('",')
    return res


def _source_url(path: str) -> str | None:
    try:
        if sys.platform == "win32":  # Mark-of-the-Web alternate data stream
            with open(path + ":Zone.Identifier", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    if line.startswith(("HostUrl=", "ReferrerUrl=")):
                        return line.split("=", 1)[1].strip()
        elif sys.platform.startswith("linux"):
            return os.getxattr(path, "user.xdg.origin.url").decode()
    except (OSError, AttributeError):
        pass
    return None


@lru_cache(maxsize=256)
def _git_root(directory: str) -> str | None:
    d = Path(directory)
    for p in (d, *d.parents):
        if (p / ".git").exists():
            return str(p)
    return None


def _git_state(path: str) -> str | None:
    """'ignored' (regenerable build output), 'tracked' (recoverable from git) or None."""
    root = _git_root(os.path.dirname(os.path.abspath(path)))
    if not root:
        return None
    try:
        if subprocess.run(["git", "-C", root, "check-ignore", "-q", path], capture_output=True, timeout=5).returncode == 0:
            return "ignored"
        r = subprocess.run(["git", "-C", root, "ls-files", "--error-unmatch", path], capture_output=True, timeout=5)
        return "tracked" if r.returncode == 0 else None
    except Exception:
        return None


def enrich(items, now: float | None = None, limit: int = 3000) -> None:
    """Fill last_used/last_app/source_url/git/score/hints on each Item (in place)."""
    now = now or time.time()
    for n, it in enumerate(items):
        if it.remote:  # on-device item: only mtime is known
            it.score, it.hints = score(it, now)
            continue
        try:
            st = os.lstat(it.path)
        except OSError:
            continue
        used, app, src, how = max(st.st_mtime, st.st_atime), None, None, "atime/mtime"
        if n < limit:
            if sys.platform.startswith("linux"):
                a, t = _linux_recent().get(it.path, (None, None))
                if t:
                    used, app, how = t, a, "desktop history"
            elif sys.platform == "win32":
                t = _windows_recent().get(os.path.basename(it.path).lower())
                if t:
                    used, how = t, "recent files"
            elif sys.platform == "darwin":
                m = _mdls(it.path)
                if m.get("used"):
                    used, how = m["used"], "Spotlight"
                src = m.get("url")
            src = src or _source_url(it.path)
            git = _git_state(it.path)
        else:
            git = None
        it.last_used, it.last_app, it.source_url, it.git_state = used, app, src, git
        it.score, it.hints = score(it, now, how)


def score(it, now: float, how: str = "") -> tuple[int, list[str]]:
    """0-100 'how safely can this go' with human-readable reasons."""
    s = 70 if it.safety == "safe" else 35
    why = []
    days = int((now - it.last_used) / 86400) if it.last_used else None
    if days is not None:
        who = f" with {it.last_app}" if it.last_app else ""
        if days < 14:
            s -= 30
            why.append(f"Used recently ({days} days ago{who}) — consider keeping it")
        elif days > 365:
            s += 20
            why.append(f"Not used for {days // 30} months{who}")
        elif days > 180:
            s += 12
            why.append(f"Not used for {days} days{who}")
        elif days > 60:
            s += 5
            why.append(f"Last used {days} days ago{who}")
    if it.git_state == "ignored":
        s += 15
        why.append("Ignored by git: regenerated by the build")
    elif it.git_state == "tracked":
        s += 10
        why.append("Tracked by git: recoverable from the repository")
    if it.source_url:
        s += 15
        why.append(f"Downloaded from {it.source_url}: can be downloaded again")
    if it.category == "Duplicates":
        s += 10
        why.append("An identical copy exists")
    return max(0, min(100, s)), why
