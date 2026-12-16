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
    print("\nRevisione: invio = includi, 'n' = escludi, 'a' = includi tutti i restanti, 'q' = annulla tutto")
    kept = []
    for n, i in enumerate(items):
        ans = input(f"[{n + 1}/{len(items)}] {human(i.size):>9} {i.category} — punteggio {i.score}/100\n    {i.path}\n    {fmt_usage(i)}\n    {'; '.join(i.hints)}\n    ({i.reason}) > ").strip().lower()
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
            print("Ripristinato:", q.restore(a.undo))
        except (KeyError, FileExistsError) as e:
            print("Errore:", e, file=sys.stderr)
            return 1
    if a.purge:
        print(f"Liberati {human(q.purge())} dalla quarantena scaduta.")
    if a.undo_list:
        for e in q.read_journal():
            print(f"{e['id']}  {human(e['size']):>9}  {time.strftime('%Y-%m-%d', time.localtime(e['ts']))}  {e['orig']}")
    return 0


def fmt_usage(i) -> str:
    bits = []
    if i.last_used:
        bits.append("ultimo uso " + time.strftime("%Y-%m-%d", time.localtime(i.last_used)) +
                    (f" ({i.last_app})" if i.last_app else ""))
    if i.source_url:
        bits.append("da " + i.source_url)
    return " · ".join(bits)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="cleanfinder", description="Trova e cancella file inutili.")
    ap.add_argument("paths", nargs="*", help="cartelle da analizzare (default: Downloads, Desktop, cache, temp)")
    ap.add_argument("--gui", action="store_true", help="apri l'interfaccia grafica")
    ap.add_argument("--large-mb", type=int, default=500)
    ap.add_argument("--old-days", type=int, default=180)
    ap.add_argument("--no-duplicates", action="store_true")
    ap.add_argument("--json", action="store_true", help="stampa il report in JSON")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                    help="escludi percorsi che combaciano col pattern (ripetibile)")
    ap.add_argument("--interactive", "-i", action="store_true",
                    help="rivedi gli elementi uno per uno e scegli cosa escludere prima di cancellare")
    ap.add_argument("--html", metavar="FILE", help="salva un report HTML navigabile")
    ap.add_argument("--elevate", action="store_true",
                    help="riavvia con privilegi di amministratore/root (il sistema chiede la password)")
    ap.add_argument("--android", nargs="?", const="", metavar="SERIALE",
                    help="analizza un telefono Android collegato via ADB (i 'paths' sono percorsi sul dispositivo, "
                         "es. /sdcard/Download)")
    ap.add_argument("--remote", metavar="NOME:PERCORSO",
                    help="analizza uno storage remoto (cloud, NAS, SFTP, S3...) tramite rclone, es. nas:condiviso/progetti")
    ap.add_argument("--read-only", action="store_true",
                    help="modalità sola lettura: nessuna cancellazione/ripristino (anche via CLEANFINDER_READONLY=1)")
    ap.add_argument("--audit", nargs="?", const=50, type=int, metavar="N",
                    help="mostra le ultime N operazioni dell'audit log (default 50)")
    ap.add_argument("--delete", choices=["safe", "all"], help="cancella gli elementi 'safe' o tutti (chiede conferma)")
    ap.add_argument("--mode", choices=["quarantine", "trash", "permanent"], default="quarantine",
                    help="quarantine (default, annullabile per 30 gg), trash (cestino OS) o permanent")
    ap.add_argument("--permanent", action="store_true", help="alias di --mode permanent")
    ap.add_argument("--undo", metavar="ID", help="ripristina dalla quarantena un elemento (ID o 'last')")
    ap.add_argument("--undo-list", action="store_true", help="elenca gli elementi in quarantena")
    ap.add_argument("--purge", action="store_true", help="elimina definitivamente dalla quarantena gli elementi più vecchi di 30 giorni")
    ap.add_argument("-y", "--yes", action="store_true", help="non chiedere conferma")
    a = ap.parse_args(argv)

    if a.read_only:
        os.environ["CLEANFINDER_READONLY"] = "1"
    if a.audit is not None:
        for r in audit.read(a.audit):
            print(f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(r['ts']))}  {r['user']}@{r['host']}  "
                  f"{r['action']:<8} {r['backend']:<12} {'OK ' if r['ok'] else 'ERR'} {r['path']}"
                  + (f"  [{r['error']}]" if r.get("error") else ""))
        return 0
    if (a.undo or a.purge) and audit.read_only():
        print("Errore: modalità sola lettura attiva.", file=sys.stderr)
        return 5
    if a.undo_list or a.undo or a.purge:
        return quarantine_cmds(a)

    if a.elevate and not is_admin():
        passthru = [x for x in (argv if argv is not None else sys.argv[1:]) if x != "--elevate"]
        if relaunch_elevated(passthru):
            print("Richiesta di privilegi inviata: prosegui nella nuova finestra/sessione.")
            return 0
        print("Impossibile ottenere i privilegi di amministratore.", file=sys.stderr)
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
            print(f"Dispositivo Android: {serial}")
            items = android.scan(serial, a.paths or None, large_mb=a.large_mb, old_days=a.old_days,
                                 duplicates=not a.no_duplicates)
        except android.AdbError as e:
            print("Errore ADB:", e, file=sys.stderr)
            return 4
    elif a.remote:
        from . import remote
        try:
            print(f"Storage remoto: {a.remote}")
            items = remote.scan(a.remote, large_mb=a.large_mb, old_days=a.old_days,
                                duplicates=not a.no_duplicates)
        except remote.RcloneError as e:
            print("Errore rclone:", e, file=sys.stderr)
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
        print(f"Report salvato in {a.html}")
    if a.json:
        print(json.dumps([i.to_dict() for i in items], indent=2, ensure_ascii=False))
    else:
        groups = defaultdict(list)
        for i in items:
            groups[i.category].append(i)
        for cat, its in sorted(groups.items(), key=lambda kv: -sum(i.size for i in kv[1])):
            print(f"\n== {cat}: {len(its)} elementi, {human(sum(i.size for i in its))}")
            for i in its[:10]:
                print(f"  [{i.safety:6}] {i.score:3}/100 {human(i.size):>9}  {i.path}")
                for h in [fmt_usage(i), *i.hints]:
                    if h:
                        print(f"             ↳ {h}")
            if len(its) > 10:
                print(f"  ... e altri {len(its) - 10}")
        print(f"\nTotale recuperabile: {human(sum(i.size for i in items))} in {len(items)} elementi")
        adm = [i for i in items if i.needs_admin]
        if adm and not is_admin():
            print(f"Nota: {len(adm)} elementi ({human(sum(i.size for i in adm))}) richiedono privilegi di "
                  "amministratore; riesegui con --elevate per poterli cancellare.")
        elif is_admin() and not serial and not a.remote:
            print("Attenzione: in esecuzione con privilegi elevati, controlla bene la selezione.")

    if a.delete and audit.read_only():
        print("Modalità sola lettura: analisi completata, nessuna cancellazione eseguita.", file=sys.stderr)
        return 5
    if a.delete:
        sel = [i for i in items if a.delete == "all" or i.safety == SAFE]
        if a.interactive:
            sel = review(sel)
        if not sel:
            print("Niente da cancellare.")
            return 0
        mode_ = "permanent" if a.permanent else a.mode
        if (serial or a.remote) and mode_ == "trash":
            mode_ = "quarantine"  # Android has no accessible OS trash
        mode = {"permanent": "DEFINITIVAMENTE", "trash": "nel cestino",
                "quarantine": "in quarantena (annullabile con --undo per 30 giorni)"}[mode_]
        print(f"\nStai per cancellare {len(sel)} elementi ({human(sum(i.size for i in sel))}) {mode}.")
        if not a.yes and input("Confermi? [s/N] ").strip().lower() not in ("s", "y"):
            print("Annullato.")
            return 1
        if not is_admin() and any(i.needs_admin for i in sel):
            print("Alcuni elementi richiedono privilegi di amministratore e probabilmente falliranno (usa --elevate).")
        if a.remote:
            r = remote.delete(sel, a.remote, mode="permanent" if mode_ == "permanent" else "quarantine")
        elif serial:
            r = android.delete(sel, serial, mode="permanent" if mode_ == "permanent" else "quarantine")
        else:
            r = delete_paths([i.path for i in sel], mode=mode_)
        print(f"Cancellati {len(r.deleted)} elementi, liberati {human(r.freed)}.")
        for p, e in r.errors:
            print(f"  errore: {p}: {e}", file=sys.stderr)
        if r.denied:
            print(f"{len(r.denied)} elementi non cancellati per permessi insufficienti: riesegui con --elevate.")
        return 0 if not r.errors else 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
