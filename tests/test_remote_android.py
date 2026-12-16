import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

from hoarderfinder import android, audit, remote
from hoarderfinder import quarantine as q
from hoarderfinder.scanner import Item

NOW = 1_800_000_000.0


def proc(out="", err="", code=0):
    return subprocess.CompletedProcess([], code, stdout=out, stderr=err)


class HomeCase(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="hf_home_")
        patcher = mock.patch.dict(os.environ, {"HOARDERFINDER_HOME": self.home})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("HOARDERFINDER_READONLY", None)


class RemoteTests(HomeCase):
    def test_split_and_join(self):
        self.assertEqual(remote.split("nas:/a/b/"), ("nas:", "a/b"))
        self.assertEqual(remote.join("nas:a", "x/y"), "nas:a/x/y")
        self.assertEqual(remote.join("nas:", "x"), "nas:x")
        for bad in ("/local/path", "C:", "nopath", "C:\\dir"):
            with self.assertRaises(remote.RcloneError):
                remote.split(bad)

    def test_rclone_errors(self):
        with mock.patch("subprocess.run", side_effect=FileNotFoundError):
            with self.assertRaisesRegex(remote.RcloneError, "not found"):
                remote._rclone("lsf", "x:")
        with mock.patch("subprocess.run", return_value=proc(err="boom\n", code=1)):
            with self.assertRaisesRegex(remote.RcloneError, "boom"):
                remote._rclone("lsf", "x:")
        with mock.patch("subprocess.run", return_value=proc(code=1)):
            with self.assertRaisesRegex(remote.RcloneError, "rclone failed"):
                remote._rclone("lsf", "x:")

    def _scan(self, entries, **kw):
        with mock.patch.object(remote, "_rclone", return_value=json.dumps(entries)):
            return remote.scan("nas:share", now=NOW, **kw)

    def test_scan_duplicates_and_quarantine_skipped(self):
        h = {"sha1": "abc"}
        entries = [
            {"Path": "a/one.bin", "Size": 10, "ModTime": "2020-01-01T00:00:00Z", "Hashes": h},
            {"Path": "b/two.bin", "Size": 10, "ModTime": "2021-01-01T00:00:00Z", "Hashes": h},
            {"Path": "c/other.bin", "Size": 10, "ModTime": "2021-01-01T00:00:00Z", "Hashes": {"sha1": "zzz"}},
            {"Path": f"{remote.QDIR}/id/x.tmp", "Size": 5, "ModTime": "2021-01-01T00:00:00Z"},
            {"Path": "dir/y.tmp", "Size": -1},
        ]
        items = self._scan(entries)
        dups = [i for i in items if i.category == "Duplicates"]
        self.assertEqual([i.path for i in dups], ["nas:share/b/two.bin"])
        self.assertIn("nas:share/a/one.bin", dups[0].reason)
        self.assertTrue(all(i.remote == "rclone:nas:share" for i in items))
        self.assertFalse(any(remote.QDIR in i.path for i in items))
        self.assertEqual(self._scan(entries, duplicates=False), [])

    def test_scan_invalid_json_and_empty(self):
        with mock.patch.object(remote, "_rclone", return_value="not json"):
            with self.assertRaises(remote.RcloneError):
                remote.scan("nas:share")
        with mock.patch.object(remote, "_rclone", return_value=""):
            self.assertEqual(remote.scan("nas:share"), [])

    def test_delete_quarantine_records_and_restores(self):
        calls = []
        with mock.patch.object(remote, "_rclone", side_effect=lambda *a, **k: calls.append(a) or ""):
            res = remote.delete([Item("nas:share/a/f.tmp", 7, "Temp", "r", "safe")], "nas:share")
        self.assertEqual(res.deleted, ["nas:share/a/f.tmp"])
        self.assertEqual(res.freed, 7)
        self.assertEqual(calls[0][0], "moveto")
        entry = q.read_journal()[0]
        self.assertTrue(entry["rclone"])
        self.assertTrue(entry["stored"].startswith(f"nas:share/{remote.QDIR}/"))

        calls.clear()
        with mock.patch.object(remote, "_rclone", side_effect=lambda *a, **k: calls.append(a) or ""):
            # `lsf` printing something means the original path is taken
            with mock.patch.object(remote, "_rclone", return_value="f.tmp\n"):
                with self.assertRaises(FileExistsError):
                    q.restore(entry["id"])
            self.assertEqual(len(q.read_journal()), 1)
        with mock.patch.object(remote, "_rclone", side_effect=remote.RcloneError("missing")) as m:
            m.side_effect = [remote.RcloneError("missing"), ""]
            self.assertEqual(q.restore(entry["id"]), "nas:share/a/f.tmp")
        self.assertEqual(q.read_journal(), [])

    def test_delete_permanent_and_protected(self):
        calls = []
        with mock.patch.object(remote, "_rclone", side_effect=lambda *a, **k: calls.append(a) or ""):
            res = remote.delete(
                [Item("nas:share/ok.tmp", 1, "T", "r", "safe"),
                 Item("other:share/x", 1, "T", "r", "safe"),
                 Item("nas:elsewhere/x", 1, "T", "r", "safe"),
                 Item("nas:share/../secret", 1, "T", "r", "safe"),
                 Item(f"nas:share/{remote.QDIR}/id/x", 1, "T", "r", "safe")],
                "nas:share", mode="permanent")
        self.assertEqual(res.deleted, ["nas:share/ok.tmp"])
        self.assertEqual(len(res.errors), 4)
        self.assertEqual(calls, [("deletefile", "nas:share/ok.tmp")])

    def test_delete_rclone_failure_reported(self):
        with mock.patch.object(remote, "_rclone", side_effect=remote.RcloneError("nope")):
            res = remote.delete([Item("nas:share/a", 1, "T", "r", "safe")], "nas:share")
        self.assertEqual(res.errors, [("nas:share/a", "nope")])
        self.assertEqual(q.read_journal(), [])

    def test_delete_at_remote_root(self):
        with mock.patch.object(remote, "_rclone", return_value=""):
            res = remote.delete([Item("nas:a.tmp", 1, "T", "r", "safe")], "nas:")
        self.assertEqual(res.deleted, ["nas:a.tmp"], res.errors)

    def test_read_only(self):
        with mock.patch.dict(os.environ, {"HOARDERFINDER_READONLY": "1"}):
            with self.assertRaises(PermissionError):
                remote.delete([], "nas:share")

    def test_purge_remote(self):
        q.record("old1", "nas:s/a", f"nas:s/{remote.QDIR}/old1/a", 5, rclone=True)
        entries = q.read_journal()
        entries[0]["ts"] = 0
        q._write(entries)
        with mock.patch.object(remote, "_rclone", return_value="") as m:
            self.assertEqual(q.purge(1), 5)
        m.assert_called_once_with("purge", f"nas:s/{remote.QDIR}/old1")
        self.assertEqual(q.read_journal(), [])

    def test_purge_remote_failure_keeps_entry(self):
        q.record("old1", "nas:s/a", f"nas:s/{remote.QDIR}/old1/a", 5, rclone=True)
        entries = q.read_journal()
        entries[0]["ts"] = 0
        q._write(entries)
        with mock.patch.object(remote, "_rclone", side_effect=remote.RcloneError("offline")):
            self.assertEqual(q.purge(1), 0)
        self.assertEqual(len(q.read_journal()), 1)


class AndroidTests(HomeCase):
    def test_is_allowed(self):
        self.assertTrue(android.is_allowed("/sdcard/Download/a.apk"))
        self.assertTrue(android.is_allowed("/storage/emulated/0/x"))
        for bad in ("/data/data/app", "/sdcard/../data/x", "/sdcard/Download/../../x",
                    android.QUARANTINE + "/id/f", "/system/bin/sh", "/sdcardx/f"):
            self.assertFalse(android.is_allowed(bad), bad)

    def test_adb_errors_and_serial_arg(self):
        with mock.patch("subprocess.run", side_effect=FileNotFoundError):
            with self.assertRaisesRegex(android.AdbError, "adb not found"):
                android._adb(None, "devices")
        with mock.patch("subprocess.run", return_value=proc(out="ok")) as m:
            android._adb("S1", "shell", "ls")
        self.assertEqual(m.call_args[0][0], ["adb", "-s", "S1", "shell", "ls"])
        with mock.patch("subprocess.run", return_value=proc(err="device offline", code=1)):
            with self.assertRaisesRegex(android.AdbError, "offline"):
                android._adb(None, "devices")

    def test_devices_and_resolve_serial(self):
        out = "List of devices attached\nAAA\tdevice\nBBB\tunauthorized\nCCC\toffline\nDDD\tdevice\n\n"
        with mock.patch.object(android, "_adb", return_value=out):
            self.assertEqual(android.devices(), ["AAA", "DDD"])
            self.assertEqual(android.resolve_serial("DDD"), "DDD")
            with self.assertRaises(android.AdbError):
                android.resolve_serial("BBB")
            with self.assertRaisesRegex(android.AdbError, "Multiple"):
                android.resolve_serial(None)
        with mock.patch.object(android, "_adb", return_value="List of devices attached\n\n"):
            with self.assertRaisesRegex(android.AdbError, "No authorized"):
                android.resolve_serial(None)
        with mock.patch.object(android, "_adb", return_value="List of devices attached\nAAA\tdevice\n"):
            self.assertEqual(android.resolve_serial(None), "AAA")

    def test_scan(self):
        def sh(serial, cmd):
            if cmd.startswith("find"):
                if "Download" in cmd:
                    return ("10|1799000000|/sdcard/Download/a.bin\n"
                            "10|1799500000|/sdcard/Download/b.bin\n"
                            "garbage line\n"
                            "5|1500000000|/sdcard/Download/.thumbnails/t.jpg\n")
                raise android.AdbError("missing")
            if cmd.startswith("sha1sum"):
                return ("aaa  /sdcard/Download/a.bin\naaa  /sdcard/Download/b.bin\n")
            return ""
        with mock.patch.object(android, "devices", return_value=["S"]), \
                mock.patch.object(android, "_sh", side_effect=sh):
            items = android.scan(roots=["/sdcard/Download", "/sdcard/DCIM", "/data/evil"], now=NOW)
        by = {i.path: i for i in items}
        dup = by["/sdcard/Download/b.bin"]
        self.assertEqual(dup.category, "Duplicates")
        self.assertIn("/sdcard/Download/a.bin", dup.reason)
        self.assertEqual(by["/sdcard/Download/.thumbnails/t.jpg"].reason, "Thumbnail/cache on device")
        self.assertTrue(all(i.remote == "S" for i in items))

    def test_delete_quarantine_and_restore_collision(self):
        cmds = []
        with mock.patch.object(android, "_sh", side_effect=lambda s, c: cmds.append(c) or ""):
            res = android.delete([Item("/sdcard/Download/a b.apk", 9, "I", "r", "review"),
                                  Item("/data/x", 1, "I", "r", "review")], "S")
        self.assertEqual(res.deleted, ["/sdcard/Download/a b.apk"])
        self.assertEqual(res.errors, [("/data/x", "Protected path")])
        self.assertIn("mv --", cmds[0])
        self.assertIn("'/sdcard/Download/a b.apk'", cmds[0])
        entry = q.read_journal()[0]
        self.assertEqual(entry["adb"], "S")

        with mock.patch.object(android, "_sh", return_value="yes\n"):
            with self.assertRaises(FileExistsError):
                q.restore(entry["id"])
        self.assertEqual(len(q.read_journal()), 1)
        with mock.patch.object(android, "_sh", return_value=""):
            self.assertEqual(q.restore("last"), "/sdcard/Download/a b.apk")
        self.assertEqual(q.read_journal(), [])

    def test_delete_permanent_and_failure(self):
        cmds = []
        with mock.patch.object(android, "_sh", side_effect=lambda s, c: cmds.append(c) or ""):
            android.delete([Item("/sdcard/x", 1, "T", "r", "safe")], "S", mode="permanent")
        self.assertTrue(cmds[0].startswith("rm -rf --"))
        with mock.patch.object(android, "_sh", side_effect=android.AdbError("gone")):
            res = android.delete([Item("/sdcard/x", 1, "T", "r", "safe")], "S")
        self.assertEqual(res.errors, [("/sdcard/x", "gone")])
        self.assertEqual(q.read_journal(), [])

    def test_read_only(self):
        with mock.patch.dict(os.environ, {"HOARDERFINDER_READONLY": "true"}):
            with self.assertRaises(PermissionError):
                android.delete([], "S")

    def test_purge_adb(self):
        q.record("o1", "/sdcard/a", f"{android.QUARANTINE}/o1/a", 4, adb="S")
        q.record("o2", "/sdcard/b", f"{android.QUARANTINE}/o2/b", 6, adb="S")
        entries = q.read_journal()
        for e in entries:
            e["ts"] = 0
        q._write(entries)
        calls = []

        def sh(s, c):
            calls.append(c)
            if "o2" in c:
                raise android.AdbError("offline")
            return ""
        with mock.patch.object(android, "_sh", side_effect=sh):
            self.assertEqual(q.purge(1), 4)
        self.assertEqual([e["id"] for e in q.read_journal()], ["o2"])


class QuarantineDeleterEdgeTests(HomeCase):
    def setUp(self):
        super().setUp()
        self.d = tempfile.mkdtemp(prefix="hf_files_")

    def _file(self, name, data=b"x"):
        p = os.path.join(self.d, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def test_restore_collision_does_not_overwrite(self):
        from hoarderfinder.deleter import delete_paths
        p = self._file("a.txt", b"old")
        self.assertEqual(delete_paths([p]).deleted, [p])
        self._file("a.txt", b"new")
        with self.assertRaises(FileExistsError):
            q.restore("last")
        with open(p, "rb") as f:
            self.assertEqual(f.read(), b"new")
        self.assertEqual(len(q.read_journal()), 1)
        os.remove(p)
        self.assertEqual(q.restore("last"), os.path.abspath(p))
        with open(p, "rb") as f:
            self.assertEqual(f.read(), b"old")

    def test_restore_recreates_missing_parent_and_unknown_ids(self):
        import shutil
        from hoarderfinder.deleter import delete_paths
        p = self._file("sub/dir/a.txt")
        delete_paths([p])
        shutil.rmtree(os.path.join(self.d, "sub"))
        q.restore(q.read_journal()[0]["id"])
        self.assertTrue(os.path.exists(p))
        with self.assertRaisesRegex(KeyError, "empty"):
            q.restore("last")
        self._file("b.txt")
        delete_paths([os.path.join(self.d, "b.txt")])
        with self.assertRaisesRegex(KeyError, "Unknown"):
            q.restore("nope")

    def test_restore_directory(self):
        from hoarderfinder.deleter import delete_paths
        self._file("dir/f.txt")
        dp = os.path.join(self.d, "dir")
        delete_paths([dp])
        self.assertFalse(os.path.exists(dp))
        q.restore("last")
        self.assertTrue(os.path.exists(os.path.join(dp, "f.txt")))

    def test_purge_only_old_entries(self):
        from hoarderfinder.deleter import delete_paths
        a, b = self._file("a", b"123"), self._file("b", b"45")
        delete_paths([a, b])
        entries = q.read_journal()
        entries[0]["ts"] = 0
        q._write(entries)
        old_dir = os.path.dirname(entries[0]["stored"])
        new_dir = os.path.dirname(entries[1]["stored"])
        self.assertEqual(q.purge(30), entries[0]["size"])
        self.assertFalse(os.path.exists(old_dir))
        self.assertTrue(os.path.exists(new_dir))
        self.assertEqual([e["id"] for e in q.read_journal()], [entries[1]["id"]])
        self.assertEqual(q.purge(30), 0)

    def test_read_journal_missing_and_blank_lines(self):
        self.assertEqual(q.read_journal(), [])
        q.record("x", "/o", "/s", 1)
        with q._journal().open("a", encoding="utf-8") as f:
            f.write("\n   \n")
        self.assertEqual(len(q.read_journal()), 1)

    def test_read_only_blocks_everything(self):
        from hoarderfinder.deleter import delete_paths
        p = self._file("a.txt")
        delete_paths([p])
        with mock.patch.dict(os.environ, {"HOARDERFINDER_READONLY": "YES"}):
            with self.assertRaises(PermissionError):
                delete_paths([p])
            with self.assertRaises(PermissionError):
                q.restore("last")
            with self.assertRaises(PermissionError):
                q.purge(0)
        self.assertEqual(len(q.read_journal()), 1)
        self.assertFalse(os.path.exists(p))

    def test_delete_missing_and_permanent(self):
        from hoarderfinder.deleter import delete_paths
        missing = os.path.join(self.d, "nope")
        res = delete_paths([missing])
        self.assertEqual(res.errors, [(missing, "No longer exists")])
        f = self._file("p.txt", b"abc")
        res = delete_paths([f], permanent=True)
        self.assertEqual((res.freed, res.deleted), (3, [f]))
        self.assertFalse(os.path.exists(f))
        self.assertEqual(q.read_journal(), [])

    def test_delete_permission_denied_is_reported(self):
        from hoarderfinder.deleter import delete_paths
        p = self._file("a.txt")
        with mock.patch("hoarderfinder.deleter.quarantine", side_effect=PermissionError("denied")):
            res = delete_paths([p])
        self.assertEqual(res.denied, [p])
        self.assertIn("Insufficient permissions", res.errors[0][1])


if __name__ == "__main__":
    unittest.main()
