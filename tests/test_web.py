"""Browser-free integration tests for the optional web API."""
import asyncio
import json
import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

try:
    import httpx
    import fastapi
except ImportError:
    httpx = None

if httpx:
    from hoarderfinder.config import Config
    from hoarderfinder.web import create_app


@unittest.skipUnless(httpx, "requires the web extra and httpx")
class WebAPITests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        env = mock.patch.dict(os.environ, {"HOARDERFINDER_HOME": str(self.root / "home"),
                                           "HOARDERFINDER_READONLY": "0"})
        env.start()
        self.addCleanup(env.stop)
        self.scan_root = self.root / "scan"
        self.scan_root.mkdir()
        (self.scan_root / "example.tmp").write_text("temporary", encoding="utf-8")
        self.origin = "http://127.0.0.1:12345"
        app = create_app("secret", self.origin, Config(), str(self.root / "state.db"))
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=self.origin)
        self.headers = {"Authorization": "Bearer secret", "Origin": self.origin}

    async def asyncTearDown(self):
        await self.client.aclose()
        self.temp.cleanup()

    async def test_token_origin_and_host(self):
        path = "/api/v1/history"
        self.assertEqual((await self.client.get(path)).status_code, 401)
        self.assertEqual((await self.client.get(path, headers={"Authorization": "Bearer wrong"})).status_code, 401)
        self.assertEqual((await self.client.get(path, headers=self.headers)).status_code, 200)
        self.assertEqual((await self.client.get(path, headers={"Authorization": "Bearer secret",
                                                               "Origin": "http://evil.example"})).status_code, 403)
        self.assertEqual((await self.client.get(path, headers={"Authorization": "Bearer secret",
                                                               "Origin": "null"})).status_code, 403)
        self.assertEqual((await self.client.get(path, headers={"Authorization": "Bearer secret",
                                                               "Host": "evil.example"})).status_code, 403)
        self.assertEqual((await self.client.get("/api/v1/openapi.json")).status_code, 401)
        spec = (await self.client.get("/api/v1/openapi.json", headers=self.headers)).json()
        self.assertIn("/api/v1/scans", spec["paths"])
        self.assertTrue(spec["paths"]["/api/v1/scans"]["post"]["security"])

    async def test_scan_stream_results_and_history(self):
        response = await self.client.post("/api/v1/scans", headers=self.headers,
                                          json={"roots": [str(self.scan_root)]})
        self.assertEqual(response.status_code, 202)
        job_id = response.json()["id"]
        response = await self.client.get(f"/api/v1/scans/{job_id}/events", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        self.assertEqual(events[-1]["status"], "complete")
        self.assertIsNotNone(events[-1]["scan_id"])
        self.assertEqual(events[-1]["phase"], "complete")
        self.assertEqual(events[-1]["files_processed"], 1)
        response = await self.client.get(f"/api/v1/scans/{job_id}/results", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([x["path"] for x in response.json()], [str(self.scan_root / "example.tmp")])
        history = (await self.client.get("/api/v1/history", headers=self.headers)).json()
        self.assertEqual(history[0]["id"], events[-1]["scan_id"])
        self.assertEqual(history[0]["status"], "complete")
        cancelled = await self.client.post(f"/api/v1/scans/{job_id}/cancel", headers=self.headers)
        self.assertEqual(cancelled.status_code, 202)
        self.assertEqual(cancelled.json()["status"], "complete")

    async def test_browse_and_system_status(self):
        nested = self.scan_root / "nested"
        nested.mkdir()
        (self.scan_root / "file.tmp").write_text("not a directory", encoding="utf-8")
        response = await self.client.get("/api/v1/browse", headers=self.headers,
                                         params={"path": str(self.scan_root)})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["path"], str(self.scan_root))
        self.assertEqual(response.json()["directories"], [{"name": "nested", "path": str(nested)}])
        self.assertEqual((await self.client.get("/api/v1/browse", headers=self.headers,
                                                params={"path": str(self.root / "missing")})).status_code, 404)
        response = await self.client.get("/api/v1/system", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["device_id"], socket.gethostname())
        self.assertIsInstance(response.json()["is_admin"], bool)

    async def test_invalid_missing_and_concurrent_scans(self):
        response = await self.client.post("/api/v1/scans", headers=self.headers,
                                          json={"roots": [str(self.root / "missing")]})
        self.assertEqual(response.status_code, 400)
        response = await self.client.post("/api/v1/scans", headers=self.headers, json={"roots": [""]})
        self.assertEqual(response.status_code, 400)
        self.assertEqual((await self.client.get("/api/v1/scans/missing/events", headers=self.headers)).status_code, 404)
        self.assertEqual((await self.client.post("/api/v1/scans/missing/cancel",
                                                 headers=self.headers)).status_code, 404)
        entered, release = threading.Event(), threading.Event()
        from hoarderfinder import web
        original = web.run_scan

        def delayed(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise TimeoutError("test scan was not released")
            return original(*args, **kwargs)

        with mock.patch.object(web, "run_scan", delayed):
            try:
                body = {"roots": [str(self.scan_root)]}
                first = await self.client.post("/api/v1/scans", headers=self.headers, json=body)
                self.assertTrue(await asyncio.to_thread(entered.wait, 5))
                self.assertEqual((await self.client.post("/api/v1/scans", headers=self.headers, json=body)).status_code, 409)
                job_id = first.json()["id"]
                self.assertEqual((await self.client.get(f"/api/v1/scans/{job_id}/results",
                                                        headers=self.headers)).status_code, 409)
            finally:
                release.set()
            response = await self.client.get(f"/api/v1/scans/{job_id}/events", headers=self.headers)
            self.assertIn('"status": "complete"', response.text)

    async def test_cancel_exposes_partial_results_and_releases_scan_slot(self):
        from hoarderfinder import web

        nested = self.scan_root / "nested"
        nested.mkdir()
        (nested / "later.tmp").write_text("not reached", encoding="utf-8")
        entered, release = threading.Event(), threading.Event()
        original = web.run_scan

        def pause_before_nested(*args, **kwargs):
            previous = kwargs["progress"]

            def progress(path):
                if path == str(nested) and not entered.is_set():
                    entered.set()
                    if not release.wait(5):
                        raise TimeoutError("test scan was not released")
                previous(path)

            kwargs["progress"] = progress
            return original(*args, **kwargs)

        with mock.patch.object(web, "run_scan", pause_before_nested):
            body = {"roots": [str(self.scan_root)]}
            started = await self.client.post("/api/v1/scans", headers=self.headers, json=body)
            job_id = started.json()["id"]
            self.assertTrue(await asyncio.to_thread(entered.wait, 5))

            try:
                stopping = await self.client.post(f"/api/v1/scans/{job_id}/cancel", headers=self.headers)
                repeated_stop = await self.client.post(f"/api/v1/scans/{job_id}/cancel",
                                                       headers=self.headers)
                pending_results = await self.client.get(f"/api/v1/scans/{job_id}/results",
                                                        headers=self.headers)
                concurrent_start = await self.client.post("/api/v1/scans", headers=self.headers, json=body)
            finally:
                release.set()
            self.assertEqual(stopping.status_code, 202)
            self.assertEqual(stopping.json()["status"], "cancelling")
            self.assertEqual(repeated_stop.json()["status"], "cancelling")
            self.assertEqual(pending_results.status_code, 409)
            self.assertEqual(concurrent_start.status_code, 409)

            events = await self.client.get(f"/api/v1/scans/{job_id}/events", headers=self.headers)
            final = [json.loads(line[6:]) for line in events.text.splitlines() if line.startswith("data: ")][-1]
            self.assertEqual(final["status"], "cancelled")
            self.assertEqual(final["phase"], "cancelled")
            partial = await self.client.get(f"/api/v1/scans/{job_id}/results", headers=self.headers)
            self.assertEqual(partial.status_code, 200)
            self.assertEqual([Path(item["path"]).name for item in partial.json()], ["example.tmp"])

            restarted = await self.client.post("/api/v1/scans", headers=self.headers, json=body)
            self.assertEqual(restarted.status_code, 202)
            completed = await self.client.get(f"/api/v1/scans/{restarted.json()['id']}/events",
                                              headers=self.headers)
            self.assertIn('"status": "complete"', completed.text)
    async def test_scan_failure_is_reported(self):
        from hoarderfinder import web
        with mock.patch.object(web, "run_scan", side_effect=OSError("scan failed")), \
                self.assertLogs("hoarderfinder.web", level="ERROR"):
            response = await self.client.post("/api/v1/scans", headers=self.headers,
                                              json={"roots": [str(self.scan_root)]})
            job_id = response.json()["id"]
            response = await self.client.get(f"/api/v1/scans/{job_id}/events", headers=self.headers)
            self.assertIn('"status": "failed"', response.text)
            self.assertIn("scan failed", response.text)
            self.assertEqual((await self.client.get(f"/api/v1/scans/{job_id}/results",
                                                    headers=self.headers)).status_code, 409)

    async def completed_scan(self):
        response = await self.client.post("/api/v1/scans", headers=self.headers,
                                          json={"roots": [str(self.scan_root)]})
        job_id = response.json()["id"]
        response = await self.client.get(f"/api/v1/scans/{job_id}/events", headers=self.headers)
        self.assertIn('"status": "complete"', response.text)
        return job_id

    async def test_quarantine_and_restore_with_conflict_and_confirmation(self):
        job_id = await self.completed_scan()
        path = self.scan_root / "example.tmp"
        endpoint = f"/api/v1/scans/{job_id}/quarantine"
        self.assertEqual((await self.client.post(endpoint, headers=self.headers,
                                                 json={"path": str(path), "confirmed": False})).status_code, 400)
        self.assertEqual((await self.client.post(endpoint, headers=self.headers,
                                                 json={"path": str(path)})).status_code, 422)
        self.assertEqual((await self.client.post(endpoint, headers=self.headers,
                                                 json={"path": str(self.root), "confirmed": True})).status_code, 400)
        self.assertTrue(path.exists())
        response = await self.client.post(endpoint, headers=self.headers,
                                          json={"path": str(path), "confirmed": True})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(path.exists())
        self.assertEqual((await self.client.get(f"/api/v1/scans/{job_id}/results",
                                                headers=self.headers)).json(), [])
        entries = (await self.client.get("/api/v1/quarantine", headers=self.headers)).json()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["orig"], str(path))
        restore = f"/api/v1/quarantine/{entries[0]['id']}/restore"
        self.assertEqual((await self.client.post(restore, headers=self.headers,
                                                 json={"confirmed": False})).status_code, 400)
        path.write_text("replacement", encoding="utf-8")
        self.assertEqual((await self.client.post(restore, headers=self.headers,
                                                 json={"confirmed": True})).status_code, 409)
        self.assertEqual(path.read_text(encoding="utf-8"), "replacement")
        path.unlink()
        self.assertEqual((await self.client.post(restore, headers=self.headers,
                                                 json={"confirmed": True})).status_code, 200)
        self.assertEqual(path.read_text(encoding="utf-8"), "temporary")
        self.assertEqual((await self.client.get("/api/v1/quarantine", headers=self.headers)).json(), [])
        self.assertEqual((await self.client.post(restore, headers=self.headers,
                                                 json={"confirmed": True})).status_code, 404)

    async def test_read_only_and_authentication_block_mutations(self):
        job_id = await self.completed_scan()
        path = self.scan_root / "example.tmp"
        endpoint = f"/api/v1/scans/{job_id}/quarantine"
        body = {"path": str(path), "confirmed": True}
        self.assertEqual((await self.client.post(endpoint, json=body)).status_code, 401)
        with mock.patch.dict(os.environ, {"HOARDERFINDER_READONLY": "1"}):
            settings = (await self.client.get("/api/v1/settings", headers=self.headers)).json()
            self.assertTrue(settings["read_only"])
            self.assertEqual((await self.client.post(endpoint, headers=self.headers, json=body)).status_code, 403)
        self.assertEqual((await self.client.post(endpoint, headers=self.headers, json=body)).status_code, 200)
        entry = (await self.client.get("/api/v1/quarantine", headers=self.headers)).json()[0]
        restore = f"/api/v1/quarantine/{entry['id']}/restore"
        with mock.patch.dict(os.environ, {"HOARDERFINDER_READONLY": "1"}):
            self.assertEqual((await self.client.post(restore, headers=self.headers,
                                                     json={"confirmed": True})).status_code, 403)
        self.assertFalse(path.exists())
        self.assertEqual(len((await self.client.get("/api/v1/quarantine", headers=self.headers)).json()), 1)

    async def test_changed_scan_item_is_not_quarantined(self):
        job_id = await self.completed_scan()
        path = self.scan_root / "example.tmp"
        path.write_text("changed since scan", encoding="utf-8")
        response = await self.client.post(f"/api/v1/scans/{job_id}/quarantine", headers=self.headers,
                                          json={"path": str(path), "confirmed": True})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(path.read_text(encoding="utf-8"), "changed since scan")
        self.assertEqual((await self.client.get("/api/v1/quarantine", headers=self.headers)).json(), [])

    async def test_web_cli_enables_read_only_before_serve(self):
        from hoarderfinder import cli
        from hoarderfinder import audit
        with mock.patch("hoarderfinder.web.serve", side_effect=lambda *args: int(audit.read_only())):
            self.assertEqual(cli.main(["--web", "--read-only"]), 1)


if __name__ == "__main__":
    unittest.main()
