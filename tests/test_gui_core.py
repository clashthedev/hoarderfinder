import os
import tempfile
import unittest

from hoarderfinder.config import Config
from hoarderfinder.control import ScanControl
from hoarderfinder.gui_core import diff_lines, history_line, local_scan
from hoarderfinder.state import StateStore


class GuiCoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "data")
        os.makedirs(self.root)
        self.db = os.path.join(self.tmp.name, "state.db")

    def write(self, name, data=b"x"):
        with open(os.path.join(self.root, name), "wb") as f:
            f.write(data)

    def test_record_history_and_diff(self):
        self.write("a.bin", b"aaa")
        _, r1 = local_scan([self.root], Config(), record=True, db_path=self.db)
        self.write("b.bin", b"bbbb")
        _, r2 = local_scan([self.root], Config(), record=True, db_path=self.db)
        with StateStore(self.db) as st:
            scans = st.list_scans(10)
            self.assertEqual({s.id for s in scans}, {r1.scan_id, r2.scan_id})
            self.assertIn(f"#{r2.scan_id}", history_line(scans[0]))
            lines = diff_lines(st.diff(r1.scan_id, r2.scan_id))
        self.assertTrue(lines[0].startswith("+1 added"))
        self.assertTrue(any("b.bin" in ln for ln in lines))

    def test_cancel_and_resume(self):
        for i in range(5):
            self.write(f"f{i}.bin", b"data%d" % i)
        ctl = ScanControl()
        ctl.cancel()
        _, res = local_scan([self.root], Config(), control=ctl, record=True, db_path=self.db)
        self.assertEqual(res.status, "cancelled")
        _, res2 = local_scan([self.root], Config(), record=True, resume=res.scan_id, db_path=self.db)
        self.assertEqual(res2.status, "complete")
        self.assertEqual(len(res2.records), 5)

    def test_no_record_leaves_no_db(self):
        self.write("a.bin")
        _, res = local_scan([self.root], Config(), db_path=self.db)
        self.assertIsNone(res.scan_id)
        self.assertFalse(os.path.exists(self.db))


if __name__ == "__main__":
    unittest.main()
