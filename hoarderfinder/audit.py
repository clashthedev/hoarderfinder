"""Enterprise controls: append-only audit log and a read-only switch."""
from __future__ import annotations

import getpass
import json
import os
import socket
import time
from pathlib import Path


def home() -> Path:
    d = Path(os.environ.get("HOARDERFINDER_HOME", Path.home() / ".hoarderfinder"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def read_only() -> bool:
    """Set HOARDERFINDER_READONLY=1 (e.g. via system policy) to forbid any deletion/restore."""
    return os.environ.get("HOARDERFINDER_READONLY", "").lower() in ("1", "true", "yes")


def require_writable() -> None:
    if read_only():
        raise PermissionError("Read-only mode is active (HOARDERFINDER_READONLY / --read-only)")


def log(action: str, path: str, *, backend: str = "local", mode: str = "", size: int = 0,
        ok: bool = True, error: str = "") -> None:
    rec = {"ts": time.time(), "user": getpass.getuser(), "host": socket.gethostname(), "action": action,
           "backend": backend, "mode": mode, "path": path, "size": size, "ok": ok}
    if error:
        rec["error"] = error
    try:
        with (home() / "audit.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass  # auditing must never block the operation's error reporting


def read(limit: int | None = None) -> list[dict]:
    try:
        lines = (home() / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    out = [json.loads(l) for l in lines if l.strip()]
    return out[-limit:] if limit else out
