"""Quarantine with undo: deleted items are moved aside, journaled, restorable on any OS, purged after N days."""
from __future__ import annotations

import json
import os
import shutil
import time
import uuid
from pathlib import Path

from . import audit

RETENTION_DAYS = 30



def qdir() -> Path:
    d = Path(os.environ.get("HOARDERFINDER_HOME", Path.home() / ".hoarderfinder")) / "quarantine"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _journal() -> Path:
    return qdir() / "journal.jsonl"


def read_journal() -> list[dict]:
    try:
        return [json.loads(l) for l in _journal().read_text(encoding="utf-8").splitlines() if l.strip()]
    except FileNotFoundError:
        return []


def _write(entries: list[dict]) -> None:
    _journal().write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries), encoding="utf-8")


def quarantine(path: str, size: int) -> str:
    entry_id = uuid.uuid4().hex[:8]
    dest = qdir() / entry_id
    dest.mkdir()
    stored = dest / os.path.basename(path.rstrip(os.sep))
    shutil.move(path, str(stored))
    audit.log("delete", os.path.abspath(path), mode="quarantine", size=size)
    with _journal().open("a", encoding="utf-8") as f:
        f.write(json.dumps({"id": entry_id, "ts": time.time(), "orig": os.path.abspath(path),
                            "stored": str(stored), "size": size}, ensure_ascii=False) + "\n")
    return entry_id


def record(entry_id: str, orig: str, stored: str, size: int, adb: str | None = None,
           rclone: bool = False) -> None:
    """Journal an item that was quarantined elsewhere (e.g. on an Android device)."""
    with _journal().open("a", encoding="utf-8") as f:
        f.write(json.dumps({"id": entry_id, "ts": time.time(), "orig": orig, "stored": stored,
                            "size": size, "adb": adb, "rclone": rclone}, ensure_ascii=False) + "\n")


def restore(entry_id: str) -> str:
    """Restore by id (or 'last'). Never overwrites: raises FileExistsError if the original path is taken."""
    audit.require_writable()
    entries = read_journal()
    if not entries:
        raise KeyError("Quarantine is empty")
    e = entries[-1] if entry_id == "last" else next((x for x in entries if x["id"] == entry_id), None)
    if e is None:
        raise KeyError(f"Unknown ID: {entry_id}")
    if e.get("rclone"):
        from . import remote
        remote.move_back(e["stored"], e["orig"])
        _write([x for x in entries if x["id"] != e["id"]])
        audit.log("restore", e["orig"], backend="rclone", size=e["size"])
        return e["orig"]
    if e.get("adb"):
        from . import android
        android.move_back(e["adb"], e["stored"], e["orig"])
        audit.log("restore", e["orig"], backend="adb", size=e["size"])
        _write([x for x in entries if x["id"] != e["id"]])
        return e["orig"]
    if os.path.lexists(e["orig"]):
        raise FileExistsError(f"Already exists: {e['orig']}")
    os.makedirs(os.path.dirname(e["orig"]), exist_ok=True)
    shutil.move(e["stored"], e["orig"])
    shutil.rmtree(os.path.dirname(e["stored"]), ignore_errors=True)
    audit.log("restore", e["orig"], size=e["size"])
    _write([x for x in entries if x["id"] != e["id"]])
    return e["orig"]


def purge(older_than_days: float = RETENTION_DAYS) -> int:
    """Permanently delete quarantined items older than the cutoff. Returns bytes freed."""
    audit.require_writable()
    keep, freed, cutoff = [], 0, time.time() - older_than_days * 86400
    for e in read_journal():
        if e["ts"] <= cutoff:
            if e.get("adb") or e.get("rclone"):
                try:
                    if e.get("rclone"):
                        from . import remote
                        remote.remove_stored(e["stored"])
                    else:
                        from . import android
                        android.remove_stored(e["adb"], e["stored"])
                except Exception:
                    keep.append(e)  # device offline: retry next time
                    continue
            else:
                shutil.rmtree(os.path.dirname(e["stored"]), ignore_errors=True)
            freed += e["size"]
            audit.log("purge", e["orig"], size=e["size"])
        else:
            keep.append(e)
    _write(keep)
    return freed
