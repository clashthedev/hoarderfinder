import os
import tempfile
import time
import unittest

from cleanfinder.deleter import delete_paths
from cleanfinder.scanner import is_protected, scan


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
        self.assertEqual(cats["a.tmp"], "File temporanei")
        self.assertEqual(cats["old.log"], "Log vecchi")
        self.assertEqual(cats["node_modules"], "Artefatti di build/cache")
        self.assertEqual(cats["empty"], "Cartelle vuote")
        self.assertEqual(cats["dup2.bin"], "Duplicati")
        self.assertNotIn("dup1.bin", cats)

    def test_permanent_delete(self):
        touch(f"{self.d}/a.tmp", b"abc")
        os.makedirs(f"{self.d}/dir/sub")
        touch(f"{self.d}/dir/sub/f", b"12")
        r = delete_paths([f"{self.d}/a.tmp", f"{self.d}/dir"], permanent=True)
        self.assertEqual(r.freed, 5)
        self.assertFalse(os.path.exists(f"{self.d}/dir"))
        self.assertEqual(r.errors, [])

    def test_protected(self):
        self.assertTrue(is_protected(os.path.expanduser("~")))
        r = delete_paths([os.path.expanduser("~")], permanent=True)
        self.assertEqual(len(r.errors), 1)


if __name__ == "__main__":
    unittest.main()
