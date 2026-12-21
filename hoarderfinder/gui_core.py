"""Tk-free helpers for the GUI: recorded/cancellable local scans, history and diff text."""
from __future__ import annotations

import time
from typing import Callable, Optional

from .cli import human
from .config import Config
from .control import ScanControl
from .scanner import local_items, run_scan
from .state import ScanDiff, ScanInfo, StateStore


def local_scan(roots, cfg: Config, *, control: Optional[ScanControl] = None, record: bool = False,
               resume: Optional[int] = None, db_path=None,
               progress: Optional[Callable[[str], None]] = None):
    """Run a local scan with the given config. Returns (items, result); result.status may be 'cancelled'."""
    control = control or ScanControl(cfg.max_files_per_sec, cfg.max_mb_per_sec)
    store = StateStore(db_path) if (record or resume) else None
    try:
        result = run_scan(roots, cfg.rules, control=control, store=store, resume=resume, progress=progress)
        return local_items(result, cfg.rules, excludes=cfg.excludes), result
    finally:
        if store is not None:
            store.close()


def history_line(s: ScanInfo) -> str:
    when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(s.started))
    return (f"#{s.id}  {when}  {s.status}  {s.item_count} items {human(s.item_bytes)}  "
            f"{', '.join(s.roots)}")


def diff_lines(d: ScanDiff, limit: int = 200) -> list:
    out = [f"+{len(d.added)} added ({human(sum(r.size for r in d.added))}), "
           f"-{len(d.removed)} removed ({human(sum(r.size for r in d.removed))}), "
           f"~{len(d.changed)} changed"]
    for tag, recs in (("+", d.added), ("-", d.removed), ("~", [n for _, n in d.changed])):
        out += [f"  {tag} {human(r.size):>9}  {r.path}" for r in recs[:limit]]
        if len(recs) > limit:
            out.append(f"  {tag} ... and {len(recs) - limit} more")
    return out
