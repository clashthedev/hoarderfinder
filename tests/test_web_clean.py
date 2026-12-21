"""Integration tests for selecting and quarantining scan results."""
import asyncio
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
class WebCleanTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.scan_root = self.root / "scan"
        self.scan_root.mkdir()
        self.first = self.scan_root / "first.tmp"
        self.second = self.scan_root / "second.tmp"
        self.first.write_text("first", encoding="utf-8")
        self.second.write_text("second", encoding="utf-8")
        self.env = mock.patch.dict("os.environ", {"HOARDERFINDER_HOME": str(self.root / "home"),
                                                  "HOARDERFINDER_READONLY": "0"})
        self.env.start()
        self.origin = "http://127.0.0.1:12345"
        app = create_app("secret", self.origin, Config(), str(self.root / "state.db"))
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=self.origin)
        self.headers = {"Authorization": "Bearer secret", "Origin": self.origin}

    async def asyncTearDown(self):
        await self.client.aclose()
        self.env.stop()
        self.temp.cleanup()

    async def scan(self):
        response = await self.client.post("/api/v1/scans", headers=self.headers,
                                          json={"roots": [str(self.scan_root)]})
        self.assertEqual(response.status_code, 202)
        job = response.json()["id"]
        response = await self.client.get(f"/api/v1/scans/{job}/events", headers=self.headers)
        self.assertIn('"status": "complete"', response.text)
        return job

    async def clean(self, job, paths):
        return await self.client.post(f"/api/v1/scans/{job}/clean", headers=self.headers,
                                      json={"paths": paths, "confirmed": True})

    async def test_only_selected_items_are_quarantined(self):
        job = await self.scan()
        response = await self.clean(job, [str(self.first)])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"deleted": [str(self.first)], "errors": [], "bytes_moved": 5})
        self.assertFalse(self.first.exists())
        self.assertTrue(self.second.exists())
        results = (await self.client.get(f"/api/v1/scans/{job}/results", headers=self.headers)).json()
        self.assertEqual([item["path"] for item in results], [str(self.second)])
        self.assertEqual((await self.clean(job, [str(self.first)])).status_code, 400)
        from hoarderfinder.quarantine import read_journal, restore
        entry = read_journal()[0]
        self.assertEqual(entry["orig"], str(self.first))
        restore(entry["id"])
        self.assertEqual(self.first.read_text(encoding="utf-8"), "first")

    async def test_rejects_unscanned_or_duplicate_selection(self):
        job = await self.scan()
        response = await self.client.post(f"/api/v1/scans/{job}/clean", headers=self.headers,
                                          json={"paths": [str(self.first)], "confirmed": False})
        self.assertEqual(response.status_code, 400)
        response = await self.client.post(f"/api/v1/scans/{job}/clean", headers=self.headers,
                                          json={"paths": [str(self.first)]})
        self.assertEqual(response.status_code, 422)
        for paths in ([str(self.first), str(self.root / "unscanned")],
                      [str(self.first), str(self.first)]):
            self.assertEqual((await self.clean(job, paths)).status_code, 400)
        self.assertEqual((await self.clean(job, [])).status_code, 422)
        self.assertTrue(self.first.exists())
        self.assertEqual((await self.clean("missing", [str(self.first)])).status_code, 404)

    async def test_changed_items_are_not_moved_and_other_items_can_succeed(self):
        job = await self.scan()
        self.first.write_text("changed since scan", encoding="utf-8")
        response = await self.clean(job, [str(self.first), str(self.second)])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["deleted"], [str(self.second)])
        self.assertEqual(response.json()["errors"][0][0], str(self.first))
        self.assertIn("changed", response.json()["errors"][0][1])
        self.assertTrue(self.first.exists())
        self.assertFalse(self.second.exists())

    async def test_read_only_blocks_cleanup(self):
        job = await self.scan()
        with mock.patch.dict("os.environ", {"HOARDERFINDER_READONLY": "1"}):
            self.assertEqual((await self.clean(job, [str(self.first)])).status_code, 403)
        self.assertTrue(self.first.exists())

    async def test_running_scan_cannot_be_cleaned(self):
        from hoarderfinder import web
        entered, release = threading.Event(), threading.Event()
        original = web.run_scan

        def delayed(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise TimeoutError("test scan was not released")
            return original(*args, **kwargs)

        with mock.patch.object(web, "run_scan", delayed):
            try:
                response = await self.client.post("/api/v1/scans", headers=self.headers,
                                                  json={"roots": [str(self.scan_root)]})
                job = response.json()["id"]
                self.assertTrue(await asyncio.to_thread(entered.wait, 5))
                self.assertEqual((await self.clean(job, [str(self.first)])).status_code, 409)
            finally:
                release.set()
            await self.client.get(f"/api/v1/scans/{job}/events", headers=self.headers)
        self.assertTrue(self.first.exists())


if __name__ == "__main__":
    unittest.main()
