# HoarderFinder Roadmap (aligned with the current code)

**Vision:** a standalone cross-platform cleanup tool that also works as a fleet: a central Docker server plus lightweight agents on phones, laptops, desktops, external drives and NAS. The server keeps one searchable index, runs scheduled scans, and monitors storage health. It suits a home server and also a business.

Legend: ✅ done · 🟡 partial · ⬜ not started

## Where the code is today (v0.1.0)

Pure-Python 3.9+ package with no mandatory dependencies. Modules: `scanner`, `insights`, `deleter`, `quarantine`, `audit`, `report`, `remote` (rclone), `android` (ADB), `privileges`, `cli`, `gui` (Tk). Windows `.exe` releases are built by GitHub Actions. Tests are a single `unittest` file, run on Linux and Windows (macOS is informational).

| Capability | Status | Notes |
|---|---|---|
| Classification: temp/backup, old logs, cache, build artifacts, empty folders, installers, old downloads, large and empty files, duplicates | ✅ | Hard-coded rules in `scanner.py` |
| Explainable reason plus 0–100 deletion-safety score, last-used, source URL, git state | ✅ | `insights.py` |
| Quarantine with undo, trash and permanent modes, 30-day purge | ✅ | `quarantine.py`, `deleter.py` |
| Append-only audit log and read-only mode (`HOARDERFINDER_READONLY`) | ✅ | `audit.py` |
| JSON and HTML reports | ✅ | `--json`, `--html` |
| Android scan over ADB, Termux support | ✅ | `android.py` |
| Remote and cloud scan through rclone (NAS, S3, OneDrive, GDrive, SFTP, WebDAV…) with server-side hashes | ✅ | `remote.py` |
| Elevated privileges, protected system paths | ✅ | `privileges.py` |
| Tk GUI | ✅ | `gui.py` |
| Scanner as a clean library with a stable schema | 🟡 | `Item.to_dict()` is the de facto schema, unversioned and incomplete (no mtime, hash or device id) |
| Config file for roots, rules and thresholds | ⬜ | Only CLI flags and env vars |
| Configurable and pluggable rules | ⬜ | Constants in `scanner.py` |
| Scheduled and repeated scans, scan history and diff | ⬜ | Every run is one-shot and nothing is stored |
| Persistent index or database, search | ⬜ | |
| Server, agent, network protocol, Docker | ⬜ | |
| Packaging | 🟡 | pip and Windows exe only; no Linux/macOS binaries, no PyPI |

## Gaps in the current design that block the server vision (fix first)

1. **No scan model for transport:** `Item` only describes files flagged as removable. A server index needs *every* file's metadata (path, size, mtime, type, hash), not just garbage.
2. **No identity:** nothing identifies a device, drive or source. External drives and NAS need a stable id so they show up as "offline" instead of "deleted".
3. **No incremental scanning:** duplicates re-hash everything each run. This needs a cache keyed by (path, size, mtime).
4. **Scan, classify and act are mixed in the CLI/GUI:** the agent will need `scan → report` and `receive approved action → execute` as separate units.
5. **Journals are local files:** quarantine and audit are `jsonl` under `~/.hoarderfinder`. The agent needs to forward them to the server.
6. **Scans are not cancellable or resumable,** and have no throttling. This matters for phones and big NAS.
7. **Tests are one file with no tests for `remote`, `android` or the GUI** (check coverage before refactoring).

## Phase 0 – Refactor into a reusable core
- [x] Versioned `ScanRecord`/`ScanResult` schema (device id, source id, mtime, hash, flags) with `schema_version`
- [x] Split the scanner into inventory (all files) and classification (rules), so a server can re-classify without rescanning
- [x] Rules as data: configurable thresholds and rule registry, with config file (TOML/YAML) for roots, excludes and rules
- [x] Local state store (SQLite) for scan cache, scan history and diff between scans
- [x] Throttling, cancel and resume support in the scan loop
- [ ] Split `cli.py` into command modules; keep behaviour identical
- [ ] Expand tests: `remote`, `android`, quarantine edge cases; keep CI on Linux, Windows, macOS
- [ ] Packaging: PyPI release, Linux and macOS binaries in `release.yml`

## Phase 1 – Standalone polish
- [ ] Space-usage reports by folder, type and age (not only flagged items)
- [ ] Platform junk rules: Windows update/temp caches, macOS caches, package-manager caches, Android app caches and thumbnails
- [ ] Scheduled local scans (cron/Task Scheduler helper, or built-in `--daemon`)
- [ ] Report history in HTML and CSV export
- [ ] Tk GUI: history/diff and rule configuration (in progress, PR #47); after that the Tk GUI is in maintenance mode only

## Web UI (primary interface, spans Phase 1 and Phase 2)

Decision: the main GUI is a responsive web UI, not a restyled Tk GUI. One UI and one REST API serve every mode, so standalone and server stay consistent:

- **Standalone (local):** `hoarderfinder --web` starts a localhost-only server with the UI; no central server needed.
- **Agent:** same core, no UI required; it pushes scans to the server over outbound HTTPS (works behind NAT, also for phones).
- **Server:** the same API and UI plus index, multiple devices, scheduler, auth and dashboards.

Stack: FastAPI/uvicorn as an optional extra (`pip install hoarderfinder[web]`, the CLI keeps zero mandatory dependencies); frontend in Svelte + Vite + TypeScript, built in CI and shipped inside the wheel and the PyInstaller build (users never need Node); responsive PWA; live scan progress over SSE/WebSocket.

Android: the UI is the PWA served by the server or local mode; scanning on the phone is done by an agent (Termux first, native app later), since a web page cannot read device files.

Security: local mode binds to 127.0.0.1 only, random per-session token, origin/CSRF checks, destructive actions default to quarantine.

- [ ] Local web server and REST API foundation (one API shared with the server)
- [ ] Scan, review and clean flow
- [ ] Quarantine and undo
- [ ] History and diff
- [ ] Rule and config editing
- [ ] Security hardening
- [ ] Packaging: built UI assets in wheel and PyInstaller binaries
- [ ] Tests

## Phase 2 – Central server MVP
- [ ] Python server (reusing the core) with versioned REST API and OpenAPI spec
- [ ] Docker image and `docker-compose` (server + PostgreSQL or SQLite volume)
- [ ] Agent mode: `hoarderfinder agent` runs on a schedule, uploads full and incremental scans, queues when offline
- [ ] Enrollment token and per-device identity; TLS required; signed or mTLS tokens
- [ ] Server-side job scheduler (per device, path, rule set)
- [ ] Agent forwards audit and quarantine journals to the server
- [ ] Server mode of the web UI: device list, last scan, space usage (extends the web UI above)

## Phase 3 – Index and search
- [ ] Incremental indexing; one table for files across all devices and sources
- [ ] Fast search by name, path, extension, size, date, hash, device
- [ ] "Where is this file" and cross-device duplicates (hash-based)
- [ ] Dashboards: usage by device, drive and type, growth over time
- [ ] Alerts and digests (low space, fast growth, new duplicates) by email or webhook
- [ ] Removable drives: offline state and re-attach detection

## Phase 4 – Remote actions and server-side connectors
- [ ] Server proposes cleanup, user approves in the UI, agent executes (never silent by default); reuse quarantine and audit
- [ ] User-enabled auto-clean policies
- [ ] Server-run connectors using the existing rclone integration (SMB, SFTP, WebDAV, OneDrive, GDrive, S3) so no agent is needed on those sources
- [ ] Android agent: Termux service first (works today), native app later
- [ ] Bandwidth and CPU limits per agent

## Phase 5 – Business use
- [ ] Multi-user accounts and roles; SSO (OIDC/LDAP)
- [ ] Per-device and per-storage permissions, groups or tenants
- [ ] Central audit log and retention reports
- [ ] Privacy controls: metadata only, path redaction; no file content leaves the device
- [ ] Scale and ops: PostgreSQL, workers, metrics, backup/restore, upgrade/migration tooling

## Cross-cutting
- Protocol versioning so older agents keep working
- Threat model: an agent that can delete files on a remote command is high-risk, so default to approval and keep `read-only` enforceable per device
- Install docs for home server, NAS and business

## Open decisions
1. Server stack: Python (shares the core, recommended) vs a separate service
2. Agent form factor per platform (Python bundle, service, native Android app)
3. Index DB: PostgreSQL only vs SQLite for small installs
4. Licensing: the repo currently carries a LICENSE file; confirm it fits a possible business edition
5. rclone on the server vs on agents (it is an external dependency today; the core promises no mandatory dependencies)
6. Decided: web UI with Svelte + Vite + TypeScript, FastAPI as an optional extra, Android agent via Termux first and native app later

## Suggested milestones
1. **M1:** Phase 0 – schema, config, SQLite state, history/diff
2. **M2:** Phase 1 – space reports and scheduled scans (a solid standalone release)
3. **M3:** Phase 2 – Docker server and one agent uploading scans
4. **M4:** Phase 3 – search and dashboards
