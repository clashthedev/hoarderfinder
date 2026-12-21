import contextlib
import io
import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

from hoarderfinder import cli
from hoarderfinder.config import Config


class CLITests(unittest.TestCase):
    def test_web_dispatch_preserves_read_only_environment_order(self):
        serve = mock.Mock(return_value=0)
        web_module = types.SimpleNamespace(serve=serve)
        with mock.patch.dict(os.environ, {"HOARDERFINDER_READONLY": "0"}), \
                mock.patch.dict(sys.modules, {"hoarderfinder.web": web_module}), \
                mock.patch("hoarderfinder.cli.load_config", return_value=Config()):
            result = cli.main(["--web", "--read-only"])
            self.assertEqual(os.environ["HOARDERFINDER_READONLY"], "0")

        self.assertEqual(result, 0)
        serve.assert_called_once()

    def test_main_records_scan_and_keeps_json_and_history_commands(self):
        with tempfile.TemporaryDirectory() as temp:
            root = os.path.join(temp, "Downloads")
            os.mkdir(root)
            path = os.path.join(root, "cleanup.tmp")
            with open(path, "wb") as file:
                file.write(b"temporary")
            db = os.path.join(temp, "state.db")
            output = io.StringIO()

            with mock.patch("hoarderfinder.cli.load_config", return_value=Config()), \
                    mock.patch("hoarderfinder.cli_scan.enrich"), \
                    contextlib.redirect_stdout(output):
                result = cli.main([root, "--record", "--state-db", db, "--json"])

            self.assertEqual(result, 0)
            report = json.loads(output.getvalue())
            self.assertEqual([item["path"] for item in report], [path])
            self.assertEqual(report[0]["category"], "Temporary files")

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = cli.main(["--history", "--state-db", db])
            self.assertEqual(result, 0)
            self.assertIn("complete", output.getvalue())
            self.assertIn(root, output.getvalue())


if __name__ == "__main__":
    unittest.main()
