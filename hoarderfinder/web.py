"""Local web server and versioned scan API."""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import secrets
import socket
import string
import threading
import uuid
import webbrowser
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

import uvicorn
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.security import HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import Config
from .control import ScanControl
from .privileges import is_admin
from .scanner import default_roots, local_items, run_scan
from .state import StateStore

log = logging.getLogger(__name__)
ASSETS = Path(__file__).parent / "web_dist"


class ScanRequest(BaseModel):
    roots: List[str] = Field(default_factory=list, description="Folders to scan; empty uses configured defaults")


class ScanStarted(BaseModel):
    id: str


class ScanProgress(BaseModel):
    id: str
    status: str
    path: Optional[str] = None
    error: Optional[str] = None
    scan_id: Optional[int] = None
    phase: Optional[str] = None
    files_processed: int = 0
    total_files: Optional[int] = None


class ScanItem(BaseModel):
    path: str
    size: int
    category: str
    reason: str
    safety: str
    needs_admin: bool
    last_used: Optional[float] = None
    last_app: Optional[str] = None
    source_url: Optional[str] = None
    git_state: Optional[str] = None
    score: int
    hints: List[str]
    remote: Optional[str] = None


class HistoryEntry(BaseModel):
    id: int
    source_id: str
    device_id: str
    roots: List[str]
    started: float
    finished: Optional[float]
    status: str
    cursor: Optional[dict]
    item_count: int
    item_bytes: int


class BrowseDirectory(BaseModel):
    name: str
    path: str


class BrowseResponse(BaseModel):
    path: Optional[str]
    directories: List[BrowseDirectory]


class SystemStatus(BaseModel):
    device_id: str
    is_admin: bool


@dataclass
class Job:
    id: str
    status: str = "running"
    path: Optional[str] = None
    error: Optional[str] = None
    scan_id: Optional[int] = None
    phase: Optional[str] = "inventory"
    files_processed: int = 0
    total_files: Optional[int] = None
    items: list = field(default_factory=list)
    control: Optional[ScanControl] = None


class ScanService:
    def __init__(self, config: Config, state_db=None):
        self.config = config
        self.state_db = state_db
        self.lock = threading.Lock()
        self.jobs: Dict[str, Job] = {}

    def start(self, roots: List[str]) -> str:
        roots = roots or self.config.roots or default_roots()
        if not roots:
            raise ValueError("No scan folders are available")
        if any(not p.strip() or not Path(p).is_dir() for p in roots):
            raise ValueError("Every scan root must be an existing directory")
        with self.lock:
            if any(j.status in ("running", "cancelling") for j in self.jobs.values()):
                raise RuntimeError("A scan is already running")
            job = Job(uuid.uuid4().hex, control=ScanControl(self.config.max_files_per_sec,
                                                            self.config.max_mb_per_sec))
            self.jobs[job.id] = job
        threading.Thread(target=self._run, args=(job, roots), daemon=True).start()
        return job.id

    def _run(self, job: Job, roots: List[str]) -> None:
        def progress(path):
            with self.lock:
                job.path = path

        def on_progress(phase, path, processed, total):
            with self.lock:
                job.phase = phase
                if path is not None:
                    job.path = path
                job.files_processed = processed
                job.total_files = total

        try:
            control = job.control
            with StateStore(self.state_db) as store:
                result = run_scan(roots, self.config.rules, control=control, store=store, progress=progress,
                                  on_progress=on_progress)
                items = local_items(result, self.config.rules, excludes=self.config.excludes)
            with self.lock:
                job.items = [item.to_dict() for item in items]
                job.scan_id = result.scan_id
                job.status = result.status
                job.phase = "complete" if result.status == "complete" else result.status
        except Exception as exc:
            log.exception("Scan failed")
            with self.lock:
                job.error = str(exc)
                job.status = "failed"
                job.phase = "failed"

    def cancel(self, job_id: str):
        with self.lock:
            job = self.jobs.get(job_id)
            if job is None:
                raise HTTPException(404, "Scan not found")
            if job.status == "running":
                job.status = "cancelling"
                if job.control:
                    job.control.cancel()
            return self._snapshot(job)

    @staticmethod
    def _snapshot(job: Job):
        return {"id": job.id, "status": job.status, "path": job.path,
                "error": job.error, "scan_id": job.scan_id, "phase": job.phase,
                "files_processed": job.files_processed, "total_files": job.total_files}

    def snapshot(self, job_id: str):
        with self.lock:
            job = self.jobs.get(job_id)
            if job is None:
                raise HTTPException(404, "Scan not found")
            return self._snapshot(job), list(job.items)

    def history(self, limit: int):
        with StateStore(self.state_db) as store:
            return [asdict(info) for info in store.list_scans(limit)]


def create_api(service: ScanService) -> APIRouter:
    """Build the versioned API separately from local-mode transport and authentication."""
    router = APIRouter(prefix="/api/v1", dependencies=[Depends(HTTPBearer())])

    @router.post("/scans", response_model=ScanStarted, status_code=202)
    def start_scan(body: ScanRequest):
        try:
            return {"id": service.start(body.roots)}
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.get("/scans/{job_id}", response_model=ScanProgress)
    def scan_status(job_id: str):
        return service.snapshot(job_id)[0]

    @router.post("/scans/{job_id}/cancel", response_model=ScanProgress, status_code=202)
    def cancel_scan(job_id: str):
        return service.cancel(job_id)

    @router.get("/scans/{job_id}/events", response_class=StreamingResponse,
                responses={200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}}})
    async def scan_events(job_id: str, request: Request):
        service.snapshot(job_id)

        async def events():
            previous = None
            while not await request.is_disconnected():
                snapshot, _ = service.snapshot(job_id)
                payload = json.dumps(snapshot)
                if payload != previous:
                    yield "data: " + payload + "\n\n"
                    previous = payload
                else:
                    yield ": keepalive\n\n"
                if snapshot["status"] in ("complete", "cancelled", "failed"):
                    break
                await asyncio.sleep(0.5)
        return StreamingResponse(events(), media_type="text/event-stream")

    @router.get("/scans/{job_id}/results", response_model=List[ScanItem])
    def scan_results(job_id: str):
        snapshot, items = service.snapshot(job_id)
        if snapshot["status"] in ("running", "cancelling"):
            raise HTTPException(409, "Scan is still running")
        if snapshot["status"] == "failed":
            raise HTTPException(409, "Scan failed")
        return items

    @router.get("/history", response_model=List[HistoryEntry])
    def history(limit: int = Query(20, ge=1, le=1000)):
        return service.history(limit)

    @router.get("/browse", response_model=BrowseResponse)
    def browse(path: Optional[str] = Query(None, description="Directory to list; omitted lists filesystem roots")):
        if path is None:
            if os.name == "nt":
                drives = [f"{letter}:{os.sep}" for letter in string.ascii_uppercase
                          if Path(f"{letter}:{os.sep}").is_dir()]
                return {"path": None, "directories": [{"name": drive, "path": drive} for drive in drives]}
            path = os.path.abspath(os.sep)
        directory = Path(os.path.abspath(os.path.expanduser(path)))
        if not directory.is_dir():
            raise HTTPException(404, "Directory not found")
        try:
            directories = [
                {"name": entry.name, "path": entry.path}
                for entry in os.scandir(directory)
                if entry.is_dir(follow_symlinks=False)
            ]
        except OSError as exc:
            raise HTTPException(403, f"Cannot list directory: {exc.strerror or exc}") from exc
        directories.sort(key=lambda entry: (entry["name"].casefold(), entry["name"]))
        return {"path": str(directory), "directories": directories}

    @router.get("/system", response_model=SystemStatus)
    def system_status():
        return {"device_id": socket.gethostname() or "unknown", "is_admin": is_admin()}

    return router


def create_app(token: str, origin: str, config: Optional[Config] = None, state_db=None) -> FastAPI:
    app = FastAPI(title="HoarderFinder API", version="1", openapi_url="/api/v1/openapi.json",
                  docs_url=None, redoc_url=None)

    @app.middleware("http")
    async def local_security(request: Request, call_next):
        if request.headers.get("host") != origin.removeprefix("http://"):
            return JSONResponse({"detail": "Invalid host"}, status_code=403)
        supplied_origin = request.headers.get("origin")
        if supplied_origin is not None and supplied_origin != origin:
            return JSONResponse({"detail": "Invalid origin"}, status_code=403)
        if request.url.path.startswith("/api/"):
            auth = request.headers.get("authorization", "")
            if not hmac.compare_digest(auth.encode("utf-8"), ("Bearer " + token).encode("utf-8")):
                return JSONResponse({"detail": "Invalid session token"}, status_code=401,
                                    headers={"WWW-Authenticate": "Bearer"})
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    app.include_router(create_api(ScanService(config or Config(), state_db)))
    if (ASSETS / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=str(ASSETS / "assets")), name="assets")

        @app.get("/", include_in_schema=False)
        def index():
            return FileResponse(str(ASSETS / "index.html"))

        @app.get("/manifest.webmanifest", include_in_schema=False)
        def manifest():
            return FileResponse(str(ASSETS / "manifest.webmanifest"), media_type="application/manifest+json")

    return app


def serve(config: Config, state_db=None) -> int:
    if not (ASSETS / "index.html").is_file():
        print("Web assets are missing. Build webui with npm ci and npm run build first.")
        return 1
    token = secrets.token_urlsafe(32)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(128)
        port = sock.getsockname()[1]
        origin = f"http://127.0.0.1:{port}"
        app = create_app(token, origin, config, state_db)
        print(f"Web interface: {origin} (press Ctrl+C to stop)")
        url = origin + "/#token=" + token
        if not webbrowser.open(url):
            print(f"Could not open a browser; open this session URL: {url}")
        uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="info",
                                      access_log=False)).run(sockets=[sock])
    return 0
