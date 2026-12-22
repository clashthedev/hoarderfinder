# HoarderFinder

HoarderFinder is a cross-platform file cleanup tool for Windows, macOS, Linux, and Android. It scans selected folders, classifies files that may be removable, and explains why each item was flagged. It requires Python 3.9 or later and has no mandatory third-party dependencies.

## Installation and usage

Install from a local checkout:

```bash
pip install .
```

Examples:

```bash
hoarderfinder --gui                         # Open the Tk graphical interface
hoarderfinder --web                         # Open the local web interface (web extra required)
hoarderfinder                               # Scan Downloads, Desktop, Documents, cache, and temp
hoarderfinder ~/Downloads --json            # Print a JSON report
hoarderfinder --delete safe                 # Confirm before quarantining safe items
hoarderfinder --delete all --permanent -y   # Permanently delete all scanned items without prompting
```

## Categories

| Category | Default safety |
|---|---|
| Temporary and backup files (`.tmp`, `.bak`, `~`, `Thumbs.db`, etc.) | safe |
| Old logs (not modified for more than 30 days) | safe |
| Older cache and temporary files | safe |
| Build artifacts (`node_modules`, `__pycache__`, etc.) | safe |
| Empty folders | safe |
| Downloaded installers, old downloads, large files, empty files, and duplicates | review |

Items marked `safe` are not guaranteed to be disposable; review the selection before deleting. Items marked `review` need particular care.

## Safety and recovery

- Deletions go to HoarderFinder's **quarantine** by default and can be undone. `--mode trash` uses the operating system trash; `--mode permanent` (or `--permanent`) permanently removes files.
- For local filesystem scans, the `.git`, `.hg`, and `.svn` directories are never scanned; this exclusion does not apply to Android or rclone scans. System paths, the home directory, and filesystem roots are protected from deletion.
- Symbolic links are not followed. Duplicate detection omits the oldest copy from the `Duplicates` category, but that file may still be flagged separately for another reason.
- Deletions require confirmation unless `-y` is supplied.
- Quarantined items can be listed with `--undo-list`, restored with `--undo ID` or `--undo last`, and permanently removed after 30 days with `--purge`. Existing files are never overwritten during restore.
- Use `--read-only` or set `HOARDERFINDER_READONLY=1` to block deletion, restore, and purge operations, including library-level operations.

## Graphical interface and reports

The web interface is optional: install a published wheel with `pip install "hoarderfinder[web]"`,
then run `hoarderfinder --web`. It binds to a random port on `127.0.0.1` and opens a browser;
keep the process running while using it. Scans are recorded in the local state database.
The versioned API is under `/api/v1`; its OpenAPI document is `/api/v1/openapi.json` and requires
the same per-session bearer token as every API request. Review scan results individually or select
several, then confirm before moving them to quarantine. Changed or unavailable items are reported
instead of moved; rescan to review them again. Quarantined items can be restored from the same page.
Quarantine does not free disk space until purged. Read-only mode disables both actions; restoring
never intentionally overwrites an existing item.

For development from a checkout, install Node.js and Python, then run:

```bash
cd webui
npm ci
npm run build
cd ..
pip install -e ".[web]"
hoarderfinder --web
```

Release CI builds the frontend before building the wheel, so wheel users do not need Node.js.

The GUI groups scan results by category or folder. Each item and group can be included in or excluded from deletion. Double-click an item or use its context menu to open its containing folder. Only `safe` items are selected by default.

The GUI also exposes the state/config features: tick **Record scan** to save a scan to the local history, **Cancel** to stop a running local scan (results are partial and deletion is disabled; recorded scans can be resumed), **History…** to list recorded scans, diff any two, or resume one, and **Load config…** to apply a TOML config (roots, excludes, rules, throttling).

The CLI supports path patterns with repeatable `--exclude '*/project/*'`, interactive review with `-i`, and navigable HTML reports with `--html report.html`. Use `--json` for machine-readable output.

For local inventory space usage, run `hoarderfinder ~/Documents --usage` (add `--json` for structured output). This read-only report includes unflagged files and groups bytes and entry counts by immediate containing folder, lowercase file extension, and modification age: 0–29, 30–179, 180–364, or 365+ days. Future timestamps are in the youngest group; missing timestamps are unknown. Folder groups are exclusive, not recursive. Overlapping scan roots are counted once. Each inventoried build-artifact directory is one entry in its own folder, with type `(artifact directory)` and unknown age because its contents are not individually inventoried. Exclusions apply to inventoried paths, not individual files inside such directories. Skipped VCS folders, symlinks, and unreadable files are not included, so totals represent inventoried logical bytes, not necessarily disk usage. Cancelled reports are partial. `--usage` supports `--record` and `--resume`, but not Android, rclone, HTML, or deletion actions.

## Administrator privileges

HoarderFinder runs with the current user's permissions by default. Items in non-writable folders are marked with a lock, and permission errors are reported without stopping the rest of the operation. Use `--elevate` in the CLI or **Restart as administrator** in the GUI to request elevated privileges (UAC on Windows, an authentication prompt on macOS, or `pkexec`/`sudo` on Linux). Protected system paths, the home directory, and filesystem roots remain protected even when elevated.

## Usage insights

- Last-used information comes from desktop history on Linux, recent files on Windows, Spotlight on macOS, or file access/modification times as a fallback.
- Download source URLs are read from platform metadata when available. Git status identifies ignored build output and tracked files.
- Each item receives an explainable deletion-safety score from 0 to 100. Recent usage reduces the score; recoverable or duplicate items can increase it.

## Android

To scan a connected device from a computer, enable USB debugging, install [Android platform-tools](https://developer.android.com/tools/releases/platform-tools), and connect the device. Run `hoarderfinder --android` (optionally specify the device serial) or use the **Android (ADB)** button in the GUI. Paths supplied on the command line refer to the device, for example `/sdcard/Download`.

Only shared storage such as `/sdcard` and `/storage/emulated` is accessible; Android's system trash is unavailable. Quarantine data is stored on the device in `/sdcard/.hoarderfinder_quarantine`, while its journal is stored on the computer. Device storage is reclaimed when items are purged or permanently deleted. Private app data (including restricted `Android/data` locations on newer Android versions) may require root and is not supported.

HoarderFinder can also run in Termux: install Python with `pkg install python`, run `termux-setup-storage`, then install the project with `pip install .` and use the `hoarderfinder` CLI.

## Remote and network storage

Mounted NAS and network shares (SMB/NFS, mapped drives, or `\\\\server\\share`) can be scanned like local folders. For cloud storage and remote protocols supported by [rclone](https://rclone.org), configure a remote with `rclone config`, then run:

```bash
hoarderfinder --remote nas:shared/projects --html report.html
```

Remote duplicate detection uses server-provided hashes without downloading file contents. Quarantined items are moved on the server to `.hoarderfinder_quarantine/` under the scanned remote; `--undo` restores them, while `--mode permanent` removes them permanently. Only paths within the scanned remote can be modified.

## Audit log and configuration

The append-only audit log is stored at `~/.hoarderfinder/audit.jsonl` by default and can be viewed with `hoarderfinder --audit 100`. Set `HOARDERFINDER_HOME` to change the location used for the audit log and local quarantine data. Set `HOARDERFINDER_READONLY=1` (for example through system policy) to enforce read-only operation.

## Config file, history and resumable scans

Rules and defaults can be set in `~/.hoarderfinder/config.toml` (or `--config FILE`; location follows `HOARDERFINDER_HOME`). Command-line options override the file. All keys are optional:

```toml
roots = ["~/Downloads", "~/Projects"]   # used when no paths are given
excludes = ["*/keep/*"]                 # same as --exclude

[thresholds]                            # large_mb, old_days, log_days, cache_days, installer_days
large_mb = 500
old_days = 180

[rules]
disabled = ["old_downloads"]            # temp, old_logs, cache, installers, large, empty_files,
                                        # old_downloads, artifact_dir, empty_dir, duplicates
temp_extensions = [".tmp", ".bak"]      # also installer_extensions, log_extensions, temp_names

[artifact_dirs]                         # replaces the built-in list
node_modules = "Node dependencies"

[[custom_rules]]                        # all given conditions must match
name = "old-videos"
category = "Old videos"
safety = "review"                       # or "safe"
extensions = [".mp4", ".mkv"]           # also name_glob, path_glob, min_mb, min_age_days
min_mb = 100
min_age_days = 365

[throttle]
max_files_per_sec = 2000
max_mb_per_sec = 50
```

`--record` stores the scan in a local SQLite database (`state.db`, or `--state-db FILE`): the inventory of every file (schema version 1), a hash cache keyed by path, size and modification time so unchanged files are not re-hashed, and scan history. `--history [N]` lists recorded scans and `--diff [ID ID]` shows files added, removed and changed between two scans (default: the last two).

`Ctrl+C` during a recorded scan cancels it cleanly, prints partial results (nothing is deleted, exit code 130) and keeps a checkpoint; continue with `--resume [ID]`. `--max-files-per-sec` and `--max-mb-per-sec` throttle the scan loop and hashing I/O.

## Roadmap alignment

The repository skill `roadmap-alignment` compares the roadmap, issues and PR
integration into the default branch, then recommends a development order based
on verified prerequisites. Ask Copilot to check roadmap alignment. Its read-only
PR integration audit can also be run with
`python .github/skills/roadmap-alignment/scripts/check_integration.py` using an
authenticated GitHub CLI; the ordering requires the skill's broader analysis.
This is an on-demand check, not continuous monitoring.

## Tests

Run the test suite with:

```bash
python -m unittest discover tests
```
