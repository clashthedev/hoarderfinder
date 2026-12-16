import ast
import os
import tempfile
import time
import shutil
import sys
import unittest
from pathlib import Path

from hoarderfinder.deleter import delete_paths
from hoarderfinder import quarantine as q
from hoarderfinder.insights import enrich
from hoarderfinder.report import build_html
from hoarderfinder.scanner import Item, is_protected, scan


def touch(path, data=b"x", age_days=0):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    t = time.time() - age_days * 86400
    os.utime(path, (t, t))


class Tests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="cf_")

    def test_classification(self):
        touch(f"{self.d}/a.tmp")
        touch(f"{self.d}/old.log", b"log", 60)
        touch(f"{self.d}/proj/node_modules/x/y.js", b"1" * 10)
        touch(f"{self.d}/dup1.bin", b"same-content", 5)
        touch(f"{self.d}/dup2.bin", b"same-content", 1)
        os.makedirs(f"{self.d}/empty")
        cats = {os.path.basename(i.path): i.category for i in scan([self.d])}
        self.assertEqual(cats["a.tmp"], "Temporary files")
        self.assertEqual(cats["old.log"], "Old logs")
        self.assertEqual(cats["node_modules"], "Build/cache artifacts")
        self.assertEqual(cats["empty"], "Empty folders")
        self.assertEqual(cats["dup2.bin"], "Duplicates")
        self.assertNotIn("dup1.bin", cats)

    def test_permanent_delete(self):
        touch(f"{self.d}/a.tmp", b"abc")
        os.makedirs(f"{self.d}/dir/sub")
        touch(f"{self.d}/dir/sub/f", b"12")
        r = delete_paths([f"{self.d}/a.tmp", f"{self.d}/dir"], permanent=True)
        self.assertEqual(r.freed, 5)
        self.assertFalse(os.path.exists(f"{self.d}/dir"))
        self.assertEqual(r.errors, [])

    def test_quarantine_undo_and_purge(self):
        os.environ["HOARDERFINDER_HOME"] = self.d + "/home"
        touch(f"{self.d}/w/a.tmp", b"abc")
        r = delete_paths([f"{self.d}/w/a.tmp"])
        self.assertFalse(os.path.exists(f"{self.d}/w/a.tmp"))
        self.assertEqual(len(q.read_journal()), 1)
        q.restore("last")
        with open(f"{self.d}/w/a.tmp", "rb") as f:
            self.assertEqual(f.read(), b"abc")
        delete_paths([f"{self.d}/w/a.tmp"])
        self.assertEqual(q.purge(older_than_days=0), 3)
        self.assertEqual(q.read_journal(), [])

    def test_score_prefers_old_unused(self):
        touch(f"{self.d}/new.tmp", b"x", 1)
        touch(f"{self.d}/old.tmp", b"x", 700)
        items = scan([self.d], duplicates=False)
        enrich(items)
        sc = {os.path.basename(i.path): i.score for i in items}
        self.assertGreater(sc["old.tmp"], sc["new.tmp"])

    def test_never_enters_git_dirs(self):
        os.makedirs(f"{self.d}/repo/.git/refs/tags")
        touch(f"{self.d}/repo/.git/x.tmp")
        self.assertEqual(scan([self.d]), [])

    def test_protected(self):
        self.assertTrue(is_protected(os.path.expanduser("~")))
        r = delete_paths([os.path.expanduser("~")], permanent=True)
        self.assertEqual(len(r.errors), 1)

    def test_html_report_and_python_39_syntax(self):
        source = (Path(__file__).parents[1] / "hoarderfinder" / "report.py").read_text(encoding="utf-8")
        for minor in range(9, min(11, sys.version_info.minor) + 1):
            ast.parse(source, feature_version=(3, minor))

        items = [Item("/tmp/example.tmp", 12, "Temporary files", "Temporary/backup file", "safe")]
        report = build_html(items)
        self.assertIn("<title>HoarderFinder</title>", report)
        self.assertIn("example.tmp", report)


if __name__ == "__main__":
    unittest.main()


FAKE_ADB = """#!/bin/sh
[ "$1" = "-s" ] && shift 2
case "$1" in
  devices) printf 'List of devices attached\\nFAKE1\\tdevice\\n\\n';;
  shell) shift; cmd=$(printf '%s' "$*" | sed "s#/sdcard#$FAKE_SDCARD#g"); out=$(sh -c "$cmd"); rc=$?
         printf '%s\\n' "$out" | sed "s#$FAKE_SDCARD#/sdcard#g"; exit $rc;;
esac
"""


@unittest.skipIf(os.name == "nt" or sys.platform == "darwin", "fake adb needs GNU coreutils")
class AndroidTests(unittest.TestCase):
    def setUp(self):
        from hoarderfinder import android
        self.android = android
        self.d = tempfile.mkdtemp(prefix="cf_adb_")
        os.makedirs(f"{self.d}/bin")
        with open(f"{self.d}/bin/adb", "w") as f:
            f.write(FAKE_ADB)
        os.chmod(f"{self.d}/bin/adb", 0o755)
        os.makedirs(f"{self.d}/sd/Download")
        self.env = {k: os.environ.get(k) for k in ("PATH", "FAKE_SDCARD", "HOARDERFINDER_HOME")}
        os.environ.update(PATH=f"{self.d}/bin:" + os.environ["PATH"], FAKE_SDCARD=f"{self.d}/sd",
                          HOARDERFINDER_HOME=f"{self.d}/home")

    def tearDown(self):
        for k, v in self.env.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        shutil.rmtree(self.d, ignore_errors=True)

    def test_scan_delete_undo(self):
        touch(f"{self.d}/sd/Download/x.crdownload", b"abc")
        touch(f"{self.d}/sd/Download/z_older.bin", b"same", age_days=10)
        touch(f"{self.d}/sd/Download/a_newer.bin", b"same", age_days=1)
        items = self.android.scan()
        cats = {os.path.basename(i.path): i.category for i in items}
        self.assertEqual(cats["x.crdownload"], "Temporary files")
        self.assertEqual(cats["a_newer.bin"], "Duplicates")
        self.assertNotIn("z_older.bin", cats)
        r = self.android.delete([i for i in items if i.path.endswith("x.crdownload")], "FAKE1")
        self.assertEqual(r.errors, [])
        self.assertFalse(os.path.exists(f"{self.d}/sd/Download/x.crdownload"))
        q.restore("last")
        self.assertTrue(os.path.exists(f"{self.d}/sd/Download/x.crdownload"))

    def test_refuses_system_paths(self):
        from hoarderfinder.scanner import Item
        r = self.android.delete([Item("/system/bin/sh", 1, "x", "x", "safe")], "FAKE1")
        self.assertEqual(len(r.errors), 1)
        self.assertFalse(self.android.is_allowed("/sdcard/../data/x"))


FAKE_RCLONE = """#!PYTHON
import hashlib, json, os, shutil, sys
root = os.environ["FAKE_REMOTE"]
def loc(p): return os.path.join(root, p.split(":", 1)[1])
a = sys.argv[1:]
if a[0] == "lsjson":
    base = loc(a[-1]); out = []
    for d, _, fs in os.walk(base):
        for f in fs:
            fp = os.path.join(d, f)
            out.append({"Path": os.path.relpath(fp, base), "Name": f, "Size": os.path.getsize(fp),
                        "ModTime": "2020-01-01T00:00:00Z",
                        "Hashes": {"sha1": hashlib.sha1(open(fp, "rb").read()).hexdigest()}})
    print(json.dumps(out))
elif a[0] == "moveto":
    os.makedirs(os.path.dirname(loc(a[2])), exist_ok=True); shutil.move(loc(a[1]), loc(a[2]))
elif a[0] == "deletefile": os.remove(loc(a[1]))
elif a[0] == "lsf":
    if not os.path.exists(loc(a[1])): sys.exit(3)
    print(os.path.basename(a[1]))
elif a[0] == "purge": shutil.rmtree(loc(a[1]))
"""


@unittest.skipIf(os.name == "nt", "fake rclone uses a POSIX shebang")
class RemoteTests(unittest.TestCase):
    def setUp(self):
        import sys
        from hoarderfinder import remote
        self.remote = remote
        self.d = tempfile.mkdtemp(prefix="cf_rc_")
        os.makedirs(f"{self.d}/bin")
        with open(f"{self.d}/bin/rclone", "w") as f:
            f.write(FAKE_RCLONE.replace("#!PYTHON", "#!" + sys.executable))
        os.chmod(f"{self.d}/bin/rclone", 0o755)
        os.makedirs(f"{self.d}/r/share")
        self.env = {k: os.environ.get(k) for k in ("PATH", "FAKE_REMOTE", "HOARDERFINDER_HOME", "HOARDERFINDER_READONLY")}
        os.environ.update(PATH=f"{self.d}/bin:" + os.environ["PATH"], FAKE_REMOTE=f"{self.d}/r",
                          HOARDERFINDER_HOME=f"{self.d}/home")
        os.environ.pop("HOARDERFINDER_READONLY", None)

    def tearDown(self):
        for k, v in self.env.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        shutil.rmtree(self.d, ignore_errors=True)

    def test_scan_quarantine_restore_audit_readonly(self):
        from hoarderfinder import audit
        touch(f"{self.d}/r/share/a.tmp", b"abc")
        touch(f"{self.d}/r/share/d1.bin", b"same")
        touch(f"{self.d}/r/share/sub/d2.bin", b"same")
        items = self.remote.scan("fake:share")
        cats = [i.category for i in items]
        self.assertIn("Temporary files", cats)
        self.assertEqual(cats.count("Duplicates"), 1)
        tmp = [i for i in items if i.path.endswith("a.tmp")]
        os.environ["HOARDERFINDER_READONLY"] = "1"
        with self.assertRaises(PermissionError):
            self.remote.delete(tmp, "fake:share")
        del os.environ["HOARDERFINDER_READONLY"]
        r = self.remote.delete(tmp, "fake:share")
        self.assertEqual(r.errors, [])
        self.assertFalse(os.path.exists(f"{self.d}/r/share/a.tmp"))
        q.restore("last")
        self.assertTrue(os.path.exists(f"{self.d}/r/share/a.tmp"))
        self.assertTrue(any(e["action"] == "delete" and e["ok"] for e in audit.read()))

    def test_refuses_paths_outside_scanned_root(self):
        from hoarderfinder.scanner import Item
        r = self.remote.delete([Item("fake:other/x", 1, "x", "x", "safe"),
                                Item("other:share/x", 1, "x", "x", "safe")], "fake:share")
        self.assertEqual(len(r.errors), 2)
