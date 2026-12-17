from __future__ import annotations

import argparse
import os
import fnmatch
import json
import signal
import sys
import threading
import time
from collections import defaultdict

from . import audit
from .config import ConfigError, load_config, with_overrides
from .control import ScanControl
from .deleter import delete_paths
from .privileges import is_admin, relaunch_elevated
from .insights import enrich
from .scanner import SAFE, default_roots, local_items, run_scan


def human(n: float) -> str:
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024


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


def quarantine_cmds(a) -> int:
    from . import quarantine as q
    if a.undo:
        try:
            print("Restored:", q.restore(a.undo))
        except (KeyError, FileExistsError) as e:
            print("Error:", e, file=sys.stderr)
            return 1
    if a.purge:
        print(f"Freed {human(q.purge())} from expired quarantine items.")
    if a.undo_list:
        for e in q.read_journal():
            print(f"{e['id']}  {human(e['size']):>9}  {time.strftime('%Y-%m-%d', time.localtime(e['ts']))}  {e['orig']}")
    return 0


def state_cmds(a) -> int:
    from .state import StateStore
    with StateStore(a.state_db) as st:
        if a.history:
            for s in st.list_scans(a.history):
                when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(s.started))
                print(f"#{s.id:<4} {when}  {s.status:<9} {s.item_count:>6} items {human(s.item_bytes):>9}  "
                      f"{s.source_id}  {', '.join(s.roots)}")
            return 0
        ids = a.diff
        if not ids:
            scans = [s for s in st.list_scans(50) if s.status == "complete"][:2]
            if len(scans) < 2:
                print("Error: need at least two completed recorded scans to diff.", file=sys.stderr)
                return 1
            ids = [scans[1].id, scans[0].id]
        if len(ids) != 2 or not all(str(i).isdigit() for i in ids) \
                or any(st.get_scan(int(i)) is None for i in ids):
            print("Error: --diff takes two existing scan ids (see --history).", file=sys.stderr)
            return 1
        d = st.diff(int(ids[0]), int(ids[1]))
        if a.json:
            print(json.dumps(d.to_dict(), indent=2, ensure_ascii=False))
            return 0
        print(f"Diff #{ids[0]} -> #{ids[1]}: +{len(d.added)} added ({human(sum(r.size for r in d.added))}), "
              f"-{len(d.removed)} removed ({human(sum(r.size for r in d.removed))}), "
              f"~{len(d.changed)} changed")
        for tag, recs in (("+", d.added), ("-", d.removed), ("~", [n for _, n in d.changed])):
            for r in recs[:20]:
                print(f"  {tag} {human(r.size):>9}  {r.path}")
            if len(recs) > 20:
                print(f"  {tag} ... and {len(recs) - 20} more")
    return 0


def local_scan(a, cfg, rules):
    """Run a local scan; returns (items, None) or (None, exit_code)."""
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
                return None, 1
            resume = info.id
            print(f"Resuming scan #{resume}: {', '.join(info.roots)}")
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
        return items, None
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


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="hoarderfinder", description="Find and remove unnecessary files.")
    ap.add_argument("paths", nargs="*", help="folders to scan (default: Downloads, Desktop, cache, temp)")
    ap.add_argument("--gui", action="store_true", help="open the graphical interface")
    ap.add_argument("--web", action="store_true", help="open the local web interface (requires the web extra)")
    ap.add_argument("--large-mb", type=int, default=None, help="large-file threshold (default: 500)")
    ap.add_argument("--old-days", type=int, default=None, help="old-download threshold (default: 180)")
    ap.add_argument("--config", metavar="FILE",
                    help="TOML config (default: $HOARDERFINDER_HOME/config.toml, ~/.hoarderfinder/config.toml)")
    ap.add_argument("--record", action="store_true",
                    help="record this scan in the local state database (history, diff, hash cache)")
    ap.add_argument("--resume", nargs="?", const="last", metavar="ID",
                    help="continue a cancelled/interrupted recorded scan (default: the latest)")
    ap.add_argument("--history", nargs="?", const=20, type=int, metavar="N",
                    help="list the last N recorded scans (default: 20)")
    ap.add_argument("--diff", nargs="*", metavar="ID",
                    help="compare two recorded scans (default: the last two completed)")
    ap.add_argument("--state-db", metavar="FILE", help="state database (default: $HOARDERFINDER_HOME/state.db)")
    ap.add_argument("--max-files-per-sec", type=float, metavar="N", help="throttle the scan loop")
    ap.add_argument("--max-mb-per-sec", type=float, metavar="N", help="throttle hashing I/O")
    ap.add_argument("--no-duplicates", action="store_true")
    ap.add_argument("--json", action="store_true", help="print the report as JSON")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                    help="exclude paths matching the pattern (repeatable)")
    ap.add_argument("--interactive", "-i", action="store_true",
                    help="review items one by one and choose which to exclude before deletion")
    ap.add_argument("--html", metavar="FILE", help="save a navigable HTML report")
    ap.add_argument("--elevate", action="store_true",
                    help="restart with administrator/root privileges (the system will prompt for a password)")
    ap.add_argument("--android", nargs="?", const="", metavar="SERIAL",
                    help="scan an Android phone connected via ADB ('paths' are paths on the device, "
                         "e.g. /sdcard/Download)")
    ap.add_argument("--remote", metavar="NAME:PATH",
                    help="scan remote storage (cloud, NAS, SFTP, S3...) via rclone, e.g. nas:shared/projects")
    ap.add_argument("--read-only", action="store_true",
                    help="read-only mode: no deletion or restore (also enabled via HOARDERFINDER_READONLY=1)")
    ap.add_argument("--audit", nargs="?", const=50, type=int, metavar="N",
                    help="show the last N audit log entries (default: 50)")
    ap.add_argument("--delete", choices=["safe", "all"], help="delete 'safe' items or all items (asks for confirmation)")
    ap.add_argument("--mode", choices=["quarantine", "trash", "permanent"], default="quarantine",
                    help="quarantine (default, undoable for 30 days), trash (OS trash), or permanent")
    ap.add_argument("--permanent", action="store_true", help="alias for --mode permanent")
    ap.add_argument("--undo", metavar="ID", help="restore an item from quarantine (ID or 'last')")
    ap.add_argument("--undo-list", action="store_true", help="list quarantined items")
    ap.add_argument("--purge", action="store_true", help="permanently remove quarantined items older than 30 days")
    ap.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation")
    a = ap.parse_args(argv)

    if a.web:
        try:
            from .web import serve
        except ImportError as e:
            if e.name not in ("fastapi", "uvicorn"):
                raise
            print("Web interface requires: pip install hoarderfinder[web]", file=sys.stderr)
            return 1
        try:
            cfg = load_config(a.config)
        except ConfigError as e:
            print("Config error:", e, file=sys.stderr)
            return 6
        cfg.rules = with_overrides(cfg.rules, large_mb=a.large_mb, old_days=a.old_days,
                                   duplicates=False if a.no_duplicates else None)
        cfg.roots = a.paths or cfg.roots
        cfg.excludes = list(a.exclude) + cfg.excludes
        cfg.max_files_per_sec = a.max_files_per_sec or cfg.max_files_per_sec
        cfg.max_mb_per_sec = a.max_mb_per_sec or cfg.max_mb_per_sec
        return serve(cfg, a.state_db)

    if a.read_only:
        os.environ["HOARDERFINDER_READONLY"] = "1"
    if a.audit is not None:
        for r in audit.read(a.audit):
            print(f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(r['ts']))}  {r['user']}@{r['host']}  "
                  f"{r['action']:<8} {r['backend']:<12} {'OK ' if r['ok'] else 'ERR'} {r['path']}"
                  + (f"  [{r['error']}]" if r.get("error") else ""))
        return 0
    if (a.undo or a.purge) and audit.read_only():
        print("Error: read-only mode is active.", file=sys.stderr)
        return 5
    if a.undo_list or a.undo or a.purge:
        return quarantine_cmds(a)
    if a.history is not None or a.diff is not None:
        return state_cmds(a)
    try:
        cfg = load_config(a.config)
    except ConfigError as e:
        print("Config error:", e, file=sys.stderr)
        return 6
    rules = with_overrides(cfg.rules, large_mb=a.large_mb, old_days=a.old_days,
                           duplicates=False if a.no_duplicates else None)
    a.large_mb, a.old_days = rules.large_mb, rules.old_days
    a.exclude = list(a.exclude) + cfg.excludes

    if a.elevate and not is_admin():
        passthru = [x for x in (argv if argv is not None else sys.argv[1:]) if x != "--elevate"]
        if relaunch_elevated(passthru):
            print("Privilege request sent: continue in the new window/session.")
            return 0
        print("Unable to obtain administrator privileges.", file=sys.stderr)
        return 3

    if a.gui:
        from .gui import run
        run()
        return 0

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
        items, rc = local_scan(a, cfg, rules)
        if rc is not None:
            return rc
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


if __name__ == "__main__":
    sys.exit(main())
