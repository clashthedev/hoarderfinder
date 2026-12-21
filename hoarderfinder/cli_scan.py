from __future__ import annotations

import fnmatch
import json
import os
import signal
import sys
import threading
import time
from collections import defaultdict

from . import audit
from .cli_common import human
from .control import ScanControl
from .deleter import delete_paths
from .insights import enrich
from .privileges import is_admin
from .scanner import SAFE, default_roots, local_items, run_scan


def review(items):
    """Show each item with size/location; the user can exclude any of them."""
    print("\nReview: Enter = include, 'n' = exclude, 'a' = include all remaining, 'q' = cancel all")
    kept = []
    for n, i in enumerate(items):
        ans = input(f"[{n + 1}/{len(items)}] {human(i.size):>9} {i.category} — score {i.score}/100\n    {i.path}\n    {fmt_usage(i)}\n    {'; '.join(i.hints)}\n    ({i.reason}) > ").strip().lower()
        if ans == "q":
            return []
        if ans == "a":
            return kept + items[n:]
        if ans != "n":
            kept.append(i)
    return kept


def local_scan(a, cfg, rules):
    """Run a local scan; return items, error code and inventory result."""
    from .state import StateStore
    control = ScanControl(a.max_files_per_sec or cfg.max_files_per_sec, a.max_mb_per_sec or cfg.max_mb_per_sec)
    store = StateStore(a.state_db) if (a.record or a.resume) else None
    resume = None
    try:
        if a.resume:
            if a.resume == "last":
                info = store.latest_resumable()
            else:
                info = store.get_scan(int(a.resume)) if a.resume.isdigit() else None
            if info is None or info.status == "complete":
                print("Error: no resumable scan found (see --history).", file=sys.stderr)
                return None, 1, None
            resume = info.id
            print(f"Resuming scan #{resume}: {', '.join(info.roots)}",
                  file=sys.stderr if a.usage else sys.stdout)
        old = None
        if threading.current_thread() is threading.main_thread():
            old = signal.signal(signal.SIGINT, lambda *_: control.cancel())
        try:
            result = run_scan(a.paths or cfg.roots or default_roots(), rules, control=control,
                              store=store, resume=resume)
        finally:
            if old is not None:
                signal.signal(signal.SIGINT, old)
        items = local_items(result, rules, excludes=cfg.excludes)
        if result.status == "cancelled":
            print("Scan cancelled; results below are partial; nothing will be deleted.", file=sys.stderr)
            if store is not None:
                print(f"Resume with: hoarderfinder --resume {result.scan_id}", file=sys.stderr)
            a.delete = None
            a.cancelled = True
        elif store is not None:
            print(f"Scan recorded as #{result.scan_id}.", file=sys.stderr)
        return items, None, result
    finally:
        if store is not None:
            store.close()


def fmt_usage(i) -> str:
    bits = []
    if i.last_used:
        bits.append("last used " + time.strftime("%Y-%m-%d", time.localtime(i.last_used)) +
                    (f" ({i.last_app})" if i.last_app else ""))
    if i.source_url:
        bits.append("from " + i.source_url)
    return " · ".join(bits)


def scan_cmd(a, cfg, rules) -> int:
    serial = None
    if a.android is not None:
        from . import android
        try:
            serial = android.resolve_serial(a.android or None)
            print(f"Android device: {serial}")
            items = android.scan(serial, a.paths or None, large_mb=a.large_mb, old_days=a.old_days,
                                 duplicates=not a.no_duplicates)
        except android.AdbError as e:
            print("ADB error:", e, file=sys.stderr)
            return 4
    elif a.remote:
        from . import remote
        try:
            print(f"Remote storage: {a.remote}")
            items = remote.scan(a.remote, large_mb=a.large_mb, old_days=a.old_days,
                                duplicates=not a.no_duplicates)
        except remote.RcloneError as e:
            print("rclone error:", e, file=sys.stderr)
            return 4
    else:
        items, rc, result = local_scan(a, cfg, rules)
        if rc is not None:
            return rc
        if a.usage:
            from .report import build_usage
            usage = build_usage(result, excludes=a.exclude)
            if a.json:
                print(json.dumps(usage, indent=2, ensure_ascii=False))
            else:
                print(f"Inventoried: {human(usage['bytes'])} in {usage['count']} entries ({usage['status']})")
                for name in ("folders", "types", "ages"):
                    print(f"\n== {name.title()}")
                    for key, entry in sorted(usage[name].items(), key=lambda kv: (-kv[1]["bytes"], kv[0])):
                        print(f"  {human(entry['bytes']):>9}  {entry['count']:>6}  {key}")
            return 130 if getattr(a, "cancelled", False) else 0
    enrich(items)
    items = [i for i in items if not any(fnmatch.fnmatch(i.path, g) for g in a.exclude)]
    if a.html:
        from .report import build_html
        with open(a.html, "w", encoding="utf-8") as f:
            f.write(build_html(items))
        print(f"Report saved to {a.html}")
    if a.json:
        print(json.dumps([i.to_dict() for i in items], indent=2, ensure_ascii=False))
    else:
        groups = defaultdict(list)
        for i in items:
            groups[i.category].append(i)
        for cat, its in sorted(groups.items(), key=lambda kv: -sum(i.size for i in kv[1])):
            print(f"\n== {cat}: {len(its)} items, {human(sum(i.size for i in its))}")
            for i in its[:10]:
                print(f"  [{i.safety:6}] {i.score:3}/100 {human(i.size):>9}  {i.path}")
                for h in [fmt_usage(i), *i.hints]:
                    if h:
                        print(f"             ↳ {h}")
            if len(its) > 10:
                print(f"  ... and {len(its) - 10} more")
        print(f"\nTotal recoverable: {human(sum(i.size for i in items))} in {len(items)} items")
        adm = [i for i in items if i.needs_admin]
        if adm and not is_admin():
            print(f"Note: {len(adm)} items ({human(sum(i.size for i in adm))}) require administrator privileges; "
                  "rerun with --elevate to delete them.")
        elif is_admin() and not serial and not a.remote:
            print("Warning: running with elevated privileges; review your selection carefully.")

    if a.delete and audit.read_only():
        print("Read-only mode: scan complete; no items were deleted.", file=sys.stderr)
        return 5
    if a.delete:
        sel = [i for i in items if a.delete == "all" or i.safety == SAFE]
        if a.interactive:
            sel = review(sel)
        if not sel:
            print("Nothing to delete.")
            return 0
        mode_ = "permanent" if a.permanent else a.mode
        if (serial or a.remote) and mode_ == "trash":
            mode_ = "quarantine"  # Android has no accessible OS trash
        mode = {"permanent": "PERMANENTLY", "trash": "to the trash",
                "quarantine": "to quarantine (undoable with --undo for 30 days)"}[mode_]
        print(f"\nYou are about to delete {len(sel)} items ({human(sum(i.size for i in sel))}) {mode}.")
        if not a.yes and input("Confirm? [y/N] ").strip().lower() not in ("y",):
            print("Cancelled.")
            return 1
        if not is_admin() and any(i.needs_admin for i in sel):
            print("Some items require administrator privileges and may fail (use --elevate).")
        if a.remote:
            r = remote.delete(sel, a.remote, mode="permanent" if mode_ == "permanent" else "quarantine")
        elif serial:
            r = android.delete(sel, serial, mode="permanent" if mode_ == "permanent" else "quarantine")
        else:
            r = delete_paths([i.path for i in sel], mode=mode_)
        print(f"Deleted {len(r.deleted)} items, freed {human(r.freed)}.")
        for p, e in r.errors:
            print(f"  error: {p}: {e}", file=sys.stderr)
        if r.denied:
            print(f"{len(r.denied)} items could not be deleted due to insufficient permissions; rerun with --elevate.")
        return 0 if not r.errors else 2
    return 130 if getattr(a, "cancelled", False) else 0

