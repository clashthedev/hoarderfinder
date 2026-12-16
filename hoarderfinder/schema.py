"""Versioned scan schema shared by the scanner, the state store and (later) a server."""
from __future__ import annotations

import socket
from dataclasses import dataclass, field
from typing import Optional

SCHEMA_VERSION = 1

# Record kinds
FILE, DIR = "file", "dir"
# Flags set by the inventory phase and consumed by the rules
F_CACHE_ROOT = "cache_root"  # lives under a cache/temp scan root
F_ARTIFACT = "artifact"      # regenerable build/cache directory (not descended into)
F_EMPTY = "empty"            # directory without any content

# Scan status
COMPLETE, CANCELLED, RUNNING = "complete", "cancelled", "running"


class SchemaVersionError(ValueError):
    pass


def default_device_id() -> str:
    return socket.gethostname() or "unknown"


@dataclass
class ScanRecord:
    """One inventoried file or directory; independent of any classification."""
    path: str
    size: int
    mtime: float
    kind: str = FILE
    device_id: str = ""
    source_id: str = "local"
    hash: Optional[str] = None  # full SHA-256 (hex) when computed
    flags: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"path": self.path, "size": self.size, "mtime": self.mtime, "kind": self.kind,
                "device_id": self.device_id, "source_id": self.source_id,
                "hash": self.hash, "flags": list(self.flags)}

    @classmethod
    def from_dict(cls, d: dict) -> "ScanRecord":
        return cls(path=d["path"], size=int(d["size"]), mtime=float(d["mtime"]),
                   kind=d.get("kind", FILE), device_id=d.get("device_id", ""),
                   source_id=d.get("source_id", "local"), hash=d.get("hash"),
                   flags=list(d.get("flags", [])))


@dataclass
class ScanResult:
    """The outcome (possibly partial) of an inventory run."""
    source_id: str = "local"
    device_id: str = ""
    roots: list = field(default_factory=list)
    started: float = 0.0
    finished: Optional[float] = None
    status: str = COMPLETE
    records: list = field(default_factory=list)
    scan_id: Optional[int] = None  # id in the local state store, if recorded
    schema_version: int = SCHEMA_VERSION

    def to_dict(self) -> dict:
        return {"schema_version": self.schema_version, "scan_id": self.scan_id,
                "source_id": self.source_id, "device_id": self.device_id, "roots": list(self.roots),
                "started": self.started, "finished": self.finished, "status": self.status,
                "records": [r.to_dict() for r in self.records]}

    @classmethod
    def from_dict(cls, d: dict) -> "ScanResult":
        v = d.get("schema_version")
        if not isinstance(v, int) or v > SCHEMA_VERSION or v < 1:
            raise SchemaVersionError(
                f"unsupported scan schema_version {v!r} (this version understands up to {SCHEMA_VERSION})")
        return cls(source_id=d.get("source_id", "local"), device_id=d.get("device_id", ""),
                   roots=list(d.get("roots", [])), started=d.get("started", 0.0),
                   finished=d.get("finished"), status=d.get("status", COMPLETE),
                   records=[ScanRecord.from_dict(r) for r in d.get("records", [])],
                   scan_id=d.get("scan_id"), schema_version=v)
