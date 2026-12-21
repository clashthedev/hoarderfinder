import sys
import time

from .cli_common import human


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

