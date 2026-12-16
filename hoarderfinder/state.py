"""Local SQLite state store: hash cache, scan history, resume checkpoints and diffs."""
from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

from .config import home_dir
from .schema import (CANCELLED, COMPLETE, RUNNING, SCHEMA_VERSION, SchemaVersionError,
                     ScanRecord, ScanResult)

_DDL = """
CREATE TABLE IF NOT EXISTS scans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    schema_version INTEGER NOT NULL,
    source_id TEXT NOT NULL,
    device_id TEXT NOT NULL,
    roots TEXT NOT NULL,
    started REAL NOT NULL,
    finished REAL,
    status TEXT NOT NULL,
    cursor TEXT,
    item_count INTEGER NOT NULL DEFAULT 0,
    item_bytes INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS records (
    scan_id INTEGER NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    kind TEXT NOT NULL,
    hash TEXT,
    flags TEXT NOT NULL,
    PRIMARY KEY (scan_id, path)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS file_cache (
    source_id TEXT NOT NULL,
    path TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    hash TEXT NOT NULL,
    PRIMARY KEY (source_id, path)
) WITHOUT ROWID;
"""


def default_db_path() -> Path:
    return home_dir() / "state.db"


@dataclass
class ScanInfo:
    id: int
    source_id: str
    device_id: str
    roots: list
    started: float
    finished: Optional[float]
    status: str
    cursor: Optional[dict]
    item_count: int
    item_bytes: int


@dataclass
class ScanDiff:
    added: list = field(default_factory=list)      # ScanRecord
    removed: list = field(default_factory=list)    # ScanRecord
    changed: list = field(default_factory=list)    # (old ScanRecord, new ScanRecord)

    def to_dict(self) -> dict:
        return {"added": [r.to_dict() for r in self.added],
                "removed": [r.to_dict() for r in self.removed],
                "changed": [{"old": o.to_dict(), "new": n.to_dict()} for o, n in self.changed]}


class StateStore:
    def __init__(self, path=None):
        self.path = Path(path) if path else default_db_path()
        if str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.path))
        self.db.execute("PRAGMA foreign_keys = ON")
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            self.db.close()
            raise SchemaVersionError(
                f"state database {self.path} uses schema {version}; this version understands up to {SCHEMA_VERSION}")
        with self.db:
            self.db.executescript(_DDL)
            self.db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> "StateStore":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ---- scans ----
    def start_scan(self, source_id: str, device_id: str, roots: Iterable[str],
                   started: Optional[float] = None) -> int:
        with self.db:
            cur = self.db.execute(
                "INSERT INTO scans (schema_version, source_id, device_id, roots, started, status) "
                "VALUES (?,?,?,?,?,?)",
                (SCHEMA_VERSION, source_id, device_id, json.dumps(list(roots)),
                 started or time.time(), RUNNING))
        return cur.lastrowid

    def save_progress(self, scan_id: int, records: Iterable[ScanRecord], cursor: Optional[dict]) -> None:
        """Atomically persist records together with the checkpoint that covers them."""
        with self.db:
            self.db.executemany(
                "INSERT OR REPLACE INTO records (scan_id, path, size, mtime, kind, hash, flags) "
                "VALUES (?,?,?,?,?,?,?)",
                [(scan_id, r.path, r.size, r.mtime, r.kind, r.hash, json.dumps(r.flags)) for r in records])
            self.db.execute("UPDATE scans SET cursor = ?, status = ? WHERE id = ?",
                            (json.dumps(cursor) if cursor is not None else None, RUNNING, scan_id))

    def finish_scan(self, scan_id: int, status: str, item_count: int = 0, item_bytes: int = 0,
                    cursor: Optional[dict] = None) -> None:
        with self.db:
            self.db.execute(
                "UPDATE scans SET status = ?, finished = ?, item_count = ?, item_bytes = ?, cursor = ? "
                "WHERE id = ?",
                (status, time.time(), item_count, item_bytes,
                 json.dumps(cursor) if cursor is not None else None, scan_id))

    @staticmethod
    def _info(row) -> ScanInfo:
        return ScanInfo(row[0], row[1], row[2], json.loads(row[3]), row[4], row[5], row[6],
                        json.loads(row[7]) if row[7] else None, row[8], row[9])

    _COLS = "id, source_id, device_id, roots, started, finished, status, cursor, item_count, item_bytes"

    def get_scan(self, scan_id: int) -> Optional[ScanInfo]:
        row = self.db.execute(f"SELECT {self._COLS} FROM scans WHERE id = ?", (scan_id,)).fetchone()
        return self._info(row) if row else None

    def list_scans(self, limit: int = 20) -> list:
        rows = self.db.execute(f"SELECT {self._COLS} FROM scans ORDER BY id DESC LIMIT ?", (limit,))
        return [self._info(r) for r in rows]

    def latest_resumable(self, source_id: Optional[str] = None) -> Optional[ScanInfo]:
        q = f"SELECT {self._COLS} FROM scans WHERE status IN (?, ?)"
        args: list = [CANCELLED, RUNNING]
        if source_id:
            q += " AND source_id = ?"
            args.append(source_id)
        row = self.db.execute(q + " ORDER BY id DESC LIMIT 1", args).fetchone()
        return self._info(row) if row else None

    def load_records(self, scan_id: int) -> list:
        rows = self.db.execute(
            "SELECT path, size, mtime, kind, hash, flags FROM records WHERE scan_id = ? ORDER BY path",
            (scan_id,))
        info = self.get_scan(scan_id)
        return [ScanRecord(path=p, size=s, mtime=m, kind=k, hash=h, flags=json.loads(f),
                           source_id=info.source_id, device_id=info.device_id)
                for p, s, m, k, h, f in rows]

    def load_result(self, scan_id: int) -> ScanResult:
        info = self.get_scan(scan_id)
        if not info:
            raise KeyError(f"no scan with id {scan_id}")
        return ScanResult(source_id=info.source_id, device_id=info.device_id, roots=info.roots,
                          started=info.started, finished=info.finished, status=info.status,
                          records=self.load_records(scan_id), scan_id=scan_id)

    def delete_scan(self, scan_id: int) -> None:
        with self.db:
            self.db.execute("DELETE FROM scans WHERE id = ?", (scan_id,))

    # ---- hash cache keyed by (path, size, mtime) ----
    def cache_get(self, source_id: str, path: str, size: int, mtime: float) -> Optional[str]:
        row = self.db.execute(
            "SELECT hash FROM file_cache WHERE source_id = ? AND path = ? AND size = ? AND mtime = ?",
            (source_id, path, size, mtime)).fetchone()
        return row[0] if row else None

    def cache_put(self, source_id: str, records: Iterable[ScanRecord]) -> None:
        with self.db:
            self.db.executemany(
                "INSERT OR REPLACE INTO file_cache (source_id, path, size, mtime, hash) VALUES (?,?,?,?,?)",
                [(source_id, r.path, r.size, r.mtime, r.hash) for r in records if r.hash])

    # ---- diff ----
    def diff(self, old_id: int, new_id: int) -> ScanDiff:
        old = {r.path: r for r in self.load_records(old_id)}
        new = {r.path: r for r in self.load_records(new_id)}
        d = ScanDiff(added=[new[p] for p in sorted(new.keys() - old.keys())],
                     removed=[old[p] for p in sorted(old.keys() - new.keys())])
        for p in sorted(old.keys() & new.keys()):
            o, n = old[p], new[p]
            same_hash = not (o.hash and n.hash) or o.hash == n.hash
            if o.size != n.size or o.mtime != n.mtime or not same_hash:
                d.changed.append((o, n))
        return d
