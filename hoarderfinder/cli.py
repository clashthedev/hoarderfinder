from __future__ import annotations

import argparse
import os
import sys
import time

from . import audit
from .cli_common import human
from .cli_quarantine import quarantine_cmds
from .cli_scan import fmt_usage, local_scan, review, scan_cmd
from .cli_state import state_cmds
from .config import ConfigError, load_config, with_overrides
from .privileges import is_admin, relaunch_elevated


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
    ap.add_argument("--usage", action="store_true",
                    help="report local inventory usage by folder, extension and modification age")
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

    if a.usage and (a.android is not None or a.remote or a.gui or a.web or a.delete or a.html
                    or a.history is not None or a.diff is not None or a.audit is not None
                    or a.undo or a.undo_list or a.purge or a.interactive):
        print("Error: --usage is a local, read-only report and cannot be combined with other actions "
              "or --html.", file=sys.stderr)
        return 1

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
        previous_readonly = os.environ.get("HOARDERFINDER_READONLY")
        if a.read_only:
            os.environ["HOARDERFINDER_READONLY"] = "1"
        try:
            return serve(cfg, a.state_db)
        finally:
            if a.read_only:
                if previous_readonly is None:
                    os.environ.pop("HOARDERFINDER_READONLY", None)
                else:
                    os.environ["HOARDERFINDER_READONLY"] = previous_readonly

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

    return scan_cmd(a, cfg, rules)


if __name__ == "__main__":
    sys.exit(main())
