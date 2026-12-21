import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

from hoarderfinder import scanner
from hoarderfinder.config import ConfigError, from_dict, loads, parse_toml_subset
from hoarderfinder.control import ScanControl
from hoarderfinder.rules import RuleConfig, classify
from hoarderfinder.scanner import inventory, run_scan, scan
from hoarderfinder.schema import SCHEMA_VERSION, ScanRecord, ScanResult, SchemaVersionError
from hoarderfinder.state import StateStore

DAY = 86400


def make_tree(base):
    for rel, data in {"Downloads/a.tmp": b"t", "Downloads/x/one.bin": b"same-data", "Downloads/y/two.bin": b"same-data",
                      "Downloads/y/z/three.bin": b"other", "Downloads/zz/four.bin": b"more"}.items():
        p = os.path.join(base, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
    os.makedirs(os.path.join(base, "Downloads", "emptydir"))


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        make_tree(self.d)
        self.root = os.path.join(self.d, "Downloads")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)


class SchemaTests(unittest.TestCase):
    def test_round_trip_and_version_check(self):
        r = ScanResult(roots=["/a"], records=[ScanRecord("/a/f", 3, 1.5, hash="h", flags=["cache_root"])])
        back = ScanResult.from_dict(r.to_dict())
        self.assertEqual(back.schema_version, SCHEMA_VERSION)
        self.assertEqual(back.records[0].to_dict(), r.records[0].to_dict())
        with self.assertRaises(SchemaVersionError):
            ScanResult.from_dict({**r.to_dict(), "schema_version": SCHEMA_VERSION + 1})


class InventoryClassifyTests(Base):
    def test_inventory_lists_all_files_and_classification_reruns_on_records(self):
        recs = list(inventory([self.root]))
        files = {os.path.basename(r.path) for r in recs if r.kind == "file"}
        self.assertEqual(files, {"a.tmp", "one.bin", "two.bin", "three.bin", "four.bin"})
        now = time.time() + 400 * DAY  # everything is "old"
        cats = {os.path.basename(i.path): i.category for i in classify(recs, RuleConfig(), now)}
        self.assertEqual(cats["a.tmp"], "Temporary files")
        self.assertEqual(cats["one.bin"], "Old downloads")
        # same records, different rules, no rescan
        cats = {os.path.basename(i.path) for i in classify(recs, RuleConfig(disabled=frozenset({"old_downloads"})), now)}
        self.assertNotIn("one.bin", cats)
        self.assertIn("emptydir", cats)

    def test_duplicates_need_hashes_in_records(self):
        recs = list(inventory([self.root]))
        self.assertFalse(any(i.category == "Duplicates" for i in classify(recs)))
        scanner.hash_duplicates(recs)
        dups = [i for i in classify(recs) if i.category == "Duplicates"]
        self.assertEqual(len(dups), 1)


class ConfigTests(unittest.TestCase):
    TEXT = '''
roots = ["~/a", "/b"]  # comment
excludes = ['*/keep/*']
[thresholds]
large_mb = 10
old_days = 5
[rules]
disabled = ["old_downloads",
            "empty_files"]
temp_extensions = [".foo"]
[artifact_dirs]
build = "Build output"
[[custom_rules]]
name = "vids"
category = "Videos"
extensions = [".mp4"]
min_mb = 1.5
[throttle]
max_files_per_sec = 100
'''

    def test_subset_parser_matches_tomllib(self):
        try:
            import tomllib
        except ImportError:
            self.skipTest("tomllib unavailable")
        self.assertEqual(parse_toml_subset(self.TEXT), tomllib.loads(self.TEXT))

    def test_config_values(self):
        c = from_dict(loads(self.TEXT))
        self.assertEqual(c.roots[1], "/b")
        self.assertEqual((c.rules.large_mb, c.rules.old_days), (10, 5))
        self.assertEqual(c.rules.temp_ext, frozenset({".foo"}))
        self.assertEqual(c.rules.artifact_dirs, {"build": "Build output"})
        self.assertEqual(c.max_files_per_sec, 100)
        rec = ScanRecord("/x/clip.mp4", 2 * 1024 * 1024, time.time())
        self.assertEqual([i.category for i in classify([rec], c.rules)], ["Videos"])

    def test_invalid_config_is_rejected(self):
        for bad in ({"bogus": 1}, {"thresholds": {"large_mb": "x"}}, {"rules": {"disabled": ["nope"]}},
                    {"custom_rules": [{"name": "n", "category": "c"}]}):
            with self.assertRaises(ConfigError):
                from_dict(bad)


class StateTests(Base):
    def test_history_diff_and_hash_cache(self):
        with StateStore(":memory:") as st:
            first = run_scan([self.root], store=st)
            self.assertEqual(st.get_scan(first.scan_id).status, "complete")
            os.remove(os.path.join(self.root, "a.tmp"))
            with open(os.path.join(self.root, "new.txt"), "w") as f:
                f.write("n")
            calls = []
            real = scanner._hash
            with mock.patch.object(scanner, "_hash", lambda p, limit=None, control=None: (
                    calls.append(limit) or real(p, limit, control))):
                second = run_scan([self.root], store=st)
            self.assertNotIn(None, calls)  # cached full hashes reused for unchanged files
            d = st.diff(first.scan_id, second.scan_id)
            self.assertEqual([os.path.basename(r.path) for r in d.added], ["new.txt"])
            self.assertEqual([os.path.basename(r.path) for r in d.removed], ["a.tmp"])
            self.assertEqual([s.id for s in st.list_scans()], [second.scan_id, first.scan_id])


class ControlTests(Base):
    def test_cancel_then_resume_matches_uninterrupted_scan(self):
        expected = sorted((i.path, i.category) for i in scan([self.root]))
        with StateStore(":memory:") as st:
            control = ScanControl()
            seen = []

            def progress(path):
                seen.append(path)
                if len(seen) == 3:
                    control.cancel()
            partial = run_scan([self.root], control=control, store=st, progress=progress)
            self.assertEqual(partial.status, "cancelled")
            self.assertLess(len(partial.records), 7)
            self.assertEqual(st.latest_resumable().id, partial.scan_id)
            final = run_scan([], store=st, resume=partial.scan_id)
            self.assertEqual(final.status, "complete")
            self.assertEqual(final.scan_id, partial.scan_id)
            got = sorted((i.path, i.category) for i in scanner.local_items(final))
            self.assertEqual(got, expected)
            with self.assertRaises(ValueError):
                run_scan([], store=st, resume=final.scan_id)

    def test_cancel_during_hashing_resumes_remaining(self):
        with StateStore(":memory:") as st:
            control = ScanControl()
            real = scanner._hash
            n = []

            def fake(p, limit=None, c=None):
                if limit is None:
                    n.append(p)
                    control.cancel()
                return real(p, limit, None)
            with mock.patch.object(scanner, "_hash", fake):
                partial = run_scan([self.root], control=control, store=st)
            self.assertEqual(partial.status, "cancelled")
            final = run_scan([], store=st, resume=partial.scan_id)
            self.assertEqual(sum(1 for i in scanner.local_items(final) if i.category == "Duplicates"), 1)

    def test_progress_reports_measured_work_and_unknown_inventory_total(self):
        events = []
        result = run_scan([self.root], on_progress=lambda *event: events.append(event))
        inventory_events = [event for event in events if event[0] == "inventory"]
        hash_events = [event for event in events if event[0] == "hashing"]
        self.assertEqual(result.status, "complete")
        self.assertIsNone(next(event for event in inventory_events if event[1] is None)[3])
        self.assertEqual(inventory_events[-1][2:], (5, 5))
        self.assertEqual(hash_events[0][2:], (0, 2))
        self.assertEqual(hash_events[-1][2:], (2, 2))

    def test_throttle_paces_files(self):
        sleeps = []
        clock = [0.0]
        control = ScanControl(max_files_per_sec=10, sleep=lambda s: (sleeps.append(s), clock.__setitem__(0, clock[0] + s)),
                              clock=lambda: clock[0])
        list(inventory([self.root], control=control))
        self.assertTrue(sleeps)
        self.assertGreaterEqual(sum(sleeps), 0.4)  # 6+ files at 10/s


if __name__ == "__main__":
    unittest.main()
