"""Delete items: to the OS trash (reversible) or permanently."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path

from . import audit
from .quarantine import quarantine
from .scanner import is_protected


@dataclass
class Result:
    freed: int = 0
    deleted: list[str] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)
    denied: list[str] = field(default_factory=list)  # failed for lack of permissions


def _trash_linux(path: str) -> None:
    base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "Trash"
    (base / "files").mkdir(parents=True, exist_ok=True)
    (base / "info").mkdir(parents=True, exist_ok=True)
    name, n = os.path.basename(path.rstrip(os.sep)), 0
    target = name
    while (base / "files" / target).exists() or (base / "info" / (target + ".trashinfo")).exists():
        n += 1
        target = f"{name}.{n}"
    (base / "info" / (target + ".trashinfo")).write_text(
        "[Trash Info]\nPath=%s\nDeletionDate=%s\n"
        % (urllib.parse.quote(os.path.abspath(path)), time.strftime("%Y-%m-%dT%H:%M:%S")))
    shutil.move(path, str(base / "files" / target))


def _trash_mac(path: str) -> None:
    script = 'tell application "Finder" to delete POSIX file "%s"' % os.path.abspath(path).replace('"', '\\"')
    subprocess.run(["osascript", "-e", script], check=True, capture_output=True)


def _trash_windows(path: str) -> None:
    import ctypes
    from ctypes import wintypes

    class FileOp(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT),
                    ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
                    ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]

    # FO_DELETE, FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_NOERRORUI | FOF_SILENT
    op = FileOp(None, 3, os.path.abspath(path) + "\0", None, 0x40 | 0x10 | 0x400 | 0x4, False, None, None)
    if ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) != 0:
        raise OSError("SHFileOperation failed")


def move_to_trash(path: str) -> None:
    if sys.platform == "win32":
        _trash_windows(path)
    elif sys.platform == "darwin":
        _trash_mac(path)
    else:
        _trash_linux(path)


def _size(path: str) -> int:
    if os.path.isdir(path) and not os.path.islink(path):
        return sum(os.lstat(os.path.join(r, f)).st_size
                   for r, _, fs in os.walk(path) for f in fs if os.path.lexists(os.path.join(r, f)))
    return os.lstat(path).st_size


def delete_paths(paths, *, permanent: bool = False, mode: str = "quarantine") -> Result:
    """mode: 'quarantine' (undoable, default), 'trash' (OS bin) or 'permanent'."""
    audit.require_writable()
    if permanent:
        mode = "permanent"
    res = Result()
    for p in paths:
        try:
            if is_protected(p):
                raise PermissionError("Protected path")
            if not os.path.lexists(p):
                raise FileNotFoundError("No longer exists")
            size = _size(p)
            if mode == "permanent":
                if os.path.isdir(p) and not os.path.islink(p):
                    shutil.rmtree(p)
                else:
                    os.remove(p)
            elif mode == "trash":
                move_to_trash(p)
            else:
                quarantine(p, size)
            if mode != "quarantine":  # quarantine() audits itself
                audit.log("delete", p, mode=mode, size=size)
            res.freed += size
            res.deleted.append(p)
        except PermissionError as e:
            if str(e) == "Protected path":
                res.errors.append((p, str(e)))
            else:
                res.denied.append(p)
                audit.log("delete", p, mode=mode, ok=False, error="Insufficient permissions")
                res.errors.append((p, "Insufficient permissions (administrator privileges may be required)"))
        except Exception as e:  # keep going on per-item errors
            res.errors.append((p, str(e)))
    return res
