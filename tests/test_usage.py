import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from hoarderfinder.cli import main
from hoarderfinder.report import build_usage
from hoarderfinder.schema import DIR, F_ARTIFACT, F_EMPTY, ScanRecord, ScanResult
from hoarderfinder.state import StateStore


class UsageTests(unittest.TestCase):
    def test_inventory_groups_and_overlapping_artifacts(self):
        now = 2_000_000_000
        root = os.path.abspath("usage-root")
        artifact = os.path.join(root, "build")
        records = [
            ScanRecord(os.path.join(root, "one.TXT"), 10, now),
            ScanRecord(os.path.join(root, "sub", "two.txt"), 20, now - 30 * 86400),
            ScanRecord(os.path.join(root, "three"), 30, now - 180 * 86400),
            ScanRecord(os.path.join(root, "four.bin"), 40, now - 365 * 86400),
            ScanRecord(os.path.join(root, "future"), 1, now + 86400),
            ScanRecord(os.path.join(root, "unknown"), 2, 0),
            ScanRecord(artifact, 50, now, DIR, flags=[F_ARTIFACT]),
            ScanRecord(os.path.join(artifact, "inside.js"), 50, now),
            ScanRecord(os.path.join(root, "empty"), 0, now, DIR, flags=[F_EMPTY]),
            ScanRecord(os.path.join(root, "ignore.tmp"), 100, now),
        ]
        result = ScanResult(records=records + [records[0]])
        report = build_usage(result, now=now, excludes=["*ignore.tmp"])
        self.assertEqual((report["count"], report["bytes"]), (7, 153))
        self.assertEqual(report["folders"][artifact], {"count": 1, "bytes": 50})
        self.assertEqual(report["types"][".txt"], {"count": 2, "bytes": 30})
        self.assertNotIn(".js", report["types"])
        self.assertEqual(report["ages"], {
            "0-29 days": {"count": 2, "bytes": 11},
            "30-179 days": {"count": 1, "bytes": 20},
            "180-364 days": {"count": 1, "bytes": 30},
            "365+ days": {"count": 1, "bytes": 40},
            "unknown": {"count": 2, "bytes": 52},
        })
        for groups in ("folders", "types", "ages"):
            self.assertEqual(sum(v["bytes"] for v in report[groups].values()), report["bytes"])

    def test_cli_json_text_excludes_and_normal_report(self):
        with tempfile.TemporaryDirectory() as root:
            sub = os.path.join(root, "sub")
            os.mkdir(sub)
            for path, data in (("normal.TXT", b"hello"), ("ignore.bin", b"ignore"),
                               (os.path.join("sub", "other.txt"), b"xy")):
                with open(os.path.join(root, path), "wb") as f:
                    f.write(data)
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                rc = main([root, sub, "--usage", "--json", "--no-duplicates", "--exclude", "*ignore.bin"])
            self.assertEqual(rc, 0)
            usage = json.loads(stdout.getvalue())
            self.assertEqual((usage["bytes"], usage["count"]), (7, 2))
            self.assertEqual(usage["types"][".txt"], {"bytes": 7, "count": 2})
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                rc = main([root, "--usage", "--no-duplicates"])
            self.assertEqual(rc, 0)
            self.assertTrue(all(f"== {title}" in stdout.getvalue() for title in ("Folders", "Types", "Ages")))
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                rc = main([root, "--json", "--no-duplicates"])
            self.assertEqual(rc, 0)
            self.assertIsInstance(json.loads(stdout.getvalue()), list)

    def test_cancelled_and_unsupported_actions(self):
        result = ScanResult(status="cancelled", records=[ScanRecord("/some/file", 4, 1)])
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch("hoarderfinder.cli_scan.run_scan", return_value=result), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            self.assertEqual(main(["--usage", "--json"]), 130)
        self.assertEqual(json.loads(stdout.getvalue())["status"], "cancelled")
        for args in (["--usage", "--delete", "all"], ["--usage", "--remote", "nas:path"],
                     ["--usage", "--android"], ["--usage", "--html", "x.html"]):
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main(args), 1)

    def test_resume_json_and_config_excludes(self):
        with tempfile.TemporaryDirectory() as root:
            db = os.path.join(root, "state.db")
            config = os.path.join(root, "config.toml")
            with open(config, "w", encoding="utf-8") as f:
                f.write('excludes = ["*ignored.bin"]\n')
            with StateStore(db) as store:
                scan_id = store.start_scan("local", "device", [root])
                store.save_progress(scan_id, [
                    ScanRecord(os.path.join(root, "keep.bin"), 4, 1),
                    ScanRecord(os.path.join(root, "ignored.bin"), 10, 1),
                ], {"inventory_done": True})
                store.finish_scan(scan_id, "cancelled", cursor={"inventory_done": True})
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
                rc = main(["--resume", str(scan_id), "--usage", "--json", "--no-duplicates",
                           "--state-db", db, "--config", config])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(stdout.getvalue())["bytes"], 4)


if __name__ == "__main__":
    unittest.main()
