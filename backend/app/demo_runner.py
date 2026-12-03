"""Bounded local demo runner, not a sandbox for arbitrary generated Python."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import BoundedSemaphore, Lock
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict

from app.execution import DispatchReceipt


class DemoResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: str
    review_id: str
    revision: int
    target: str = "bundled-demo (separate-process ASGI requests; no external network)"
    status: str
    created_at: datetime
    expires_at: datetime
    results: list[dict]
    summary: dict[str, int]
    error: str | None = None


class BundledDemoRunner:
    def __init__(self):
        self._jobs = {}
        self._lock = Lock()
        self._slots = BoundedSemaphore(2)

    def _cleanup(self):
        now = datetime.now(timezone.utc)
        for key in list(self._jobs):
            if self._jobs[key].expires_at <= now:
                del self._jobs[key]

    def get(self, job_id):
        with self._lock:
            self._cleanup()
            if job_id not in self._jobs:
                raise HTTPException(404, "Execution result not found or expired.")
            return self._jobs[job_id].model_copy(deep=True)

    def submit(self, job):
        payload = job.plan.model_dump_json()
        if len(job.plan.cases) > 20 or len(payload.encode()) > 262144:
            raise HTTPException(413, "Demo runner accepts at most 20 cases and 256 KiB per plan.")
        if not self._slots.acquire(blocking=False):
            raise HTTPException(429, "Two demo executions are already running. Try again later.")
        job_id = str(uuid4())
        now = datetime.now(timezone.utc)
        report = DemoResult(job_id=job_id, review_id=job.review_id, revision=job.revision,
                            status="running", created_at=now, expires_at=now + timedelta(hours=1),
                            results=[], summary={})
        try:
            with self._lock:
                self._cleanup()
                if len(self._jobs) >= 100:
                    raise HTTPException(503, "Demo result storage is full. Wait for results to expire.")
                self._jobs[job_id] = report.model_copy(deep=True)
            # Whitelist platform necessities, never inherit provider keys or arbitrary PYTHONPATH.
            environment = {key: os.environ[key] for key in ("SystemRoot", "WINDIR", "TEMP", "TMP") if key in os.environ}
            worker = Path(__file__).with_name("demo_worker.py").resolve()
            try:
                completed = subprocess.run(
                    [sys.executable, "-I", str(worker)], input=payload,
                    capture_output=True, text=True, encoding="utf-8", timeout=15,
                    env=environment, cwd=str(worker.parent),
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if completed.returncode != 0 or len(completed.stdout.encode()) > 1048576:
                    report.status = "runner_error"
                    report.error = "Worker failed or exceeded its output limit. No API defect inferred."
                else:
                    report.results = json.loads(completed.stdout)
                    report.status = "completed"
                    report.summary = {key: sum(item["outcome"] == key for item in report.results)
                                      for key in ("passed", "api_defect", "unsupported")}
            except subprocess.TimeoutExpired:
                report.status = "runner_error"
                report.error = "Worker exceeded its 15-second limit and was terminated."
            except (OSError, ValueError, KeyError):
                report.status = "runner_error"
                report.error = "Worker could not produce a valid report. No API defect inferred."
            with self._lock:
                self._jobs[job_id] = report
            return DispatchReceipt(job_id=job_id, review_id=job.review_id, revision=job.revision)
        finally:
            self._slots.release()
