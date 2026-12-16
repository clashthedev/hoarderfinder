from __future__ import annotations

import argparse
import os
import fnmatch
import json
import sys
import time
from collections import defaultdict

from . import audit
from .deleter import delete_paths
from .privileges import is_admin, relaunch_elevated
from .insights import enrich
from .scanner import SAFE, default_roots, scan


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
    ap.add_argument("--large-mb", type=int, default=500)
    ap.add_argument("--old-days", type=int, default=180)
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
        items = scan(a.paths or default_roots(), large_mb=a.large_mb, old_days=a.old_days,
                     duplicates=not a.no_duplicates)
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
