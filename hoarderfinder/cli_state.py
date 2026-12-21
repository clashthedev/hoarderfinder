import json
import sys
import time

from .cli_common import human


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

