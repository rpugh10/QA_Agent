"""Bounded trusted interpreter adapter. Never executes model-authored source code."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import BoundedSemaphore, Lock
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel

from app.execution import DispatchReceipt
from app.targets import configured_targets, pin_target, target_credentials


class ExecutionReport(BaseModel):
    job_id: str
    review_id: str
    revision: int
    target_id: str
    status: str
    created_at: datetime
    expires_at: datetime
    results: list[dict]
    summary: dict[str, int]
    error: str | None = None


class HttpRunner:
    def __init__(self):
        self._lock = Lock()
        self._slots = BoundedSemaphore(2)
        self._reports = {}
        self._artifacts = {}
        self._keys = {}

    def _cleanup(self):
        now = datetime.now(timezone.utc)
        for key in list(self._reports):
            if self._reports[key].expires_at <= now:
                del self._reports[key]
                self._artifacts.pop(key, None)
        self._keys = {key: job_id for key, job_id in self._keys.items() if job_id in self._reports}

    def get(self, job_id):
        with self._lock:
            self._cleanup()
            if job_id not in self._reports:
                raise HTTPException(404, "Execution result not found or expired.")
            return self._reports[job_id].model_copy(deep=True)

    def artifact(self, job_id):
        self.get(job_id)
        with self._lock:
            if job_id not in self._artifacts:
                raise HTTPException(404, "Artifact expired.")
            return self._artifacts[job_id]

    def submit(self, job):
        try:
            targets = configured_targets()
        except ValueError as exc:
            raise HTTPException(503, "Administrator target configuration is invalid.") from exc
        if not job.target_id or job.target_id not in targets:
            raise HTTPException(409, "Select a configured target and approve that revision before execution.")
        try:
            target = pin_target(targets[job.target_id])
            target["headers"] = target_credentials(job.target_id)
        except (ValueError, OSError) as exc:
            raise HTTPException(400, "Target resolution or network policy check failed.") from exc
        artifact = job.plan.model_dump_json()
        if len(job.plan.cases) > 20 or len(artifact.encode()) > 200000:
            raise HTTPException(413, "Execution supports at most 20 cases and 200 KB of plan data.")
        if sum(1 + len(c.setup_steps) + len(c.verification_steps) + len(c.cleanup_steps) for c in job.plan.cases) > 50:
            raise HTTPException(413, "Execution is limited to 50 total HTTP steps.")
        key = (job.review_id, job.revision, job.target_id)
        now = datetime.now(timezone.utc)
        with self._lock:
            self._cleanup()
            if key in self._keys:
                return DispatchReceipt(job_id=self._keys[key], review_id=job.review_id, revision=job.revision)
            if len(self._reports) >= 100:
                raise HTTPException(503, "Result storage is full. Wait for expiry.")
            if not self._slots.acquire(blocking=False):
                raise HTTPException(429, "Two executions are already active.")
            job_id = str(uuid4())
            report = ExecutionReport(job_id=job_id, review_id=job.review_id, revision=job.revision,
                                     target_id=job.target_id, status="running", created_at=now,
                                     expires_at=now + timedelta(hours=1), results=[], summary={})
            self._reports[job_id] = report.model_copy(deep=True)
            self._keys[key] = job_id
            self._artifacts[job_id] = artifact
        try:
            worker = Path(__file__).with_name("http_worker.py").resolve()
            payload = json.dumps({"plan": json.loads(artifact), "target": target})
            environment = {key: os.environ[key] for key in ("SystemRoot", "WINDIR", "TEMP", "TMP") if key in os.environ}
            try:
                completed = subprocess.run([sys.executable, "-I", str(worker)], input=payload,
                    text=True, encoding="utf-8", capture_output=True, timeout=60, env=environment,
                    cwd=str(worker.parent), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                if completed.returncode != 0 or len(completed.stdout.encode()) > 1048576:
                    raise ValueError("Worker failure")
                results = json.loads(completed.stdout)
                if not isinstance(results, list) or len(results) != len(job.plan.cases):
                    raise ValueError("Invalid report")
                report.results = results
                report.summary = {key: sum(item["outcome"] == key for item in results) for key in
                                  {item["outcome"] for item in results}}
                report.status = "completed"
            except subprocess.TimeoutExpired:
                report.status = "runner_error"
                report.error = "60-second worker deadline exceeded. State may require manual reset. No pass inferred."
            except (OSError, ValueError, KeyError, TypeError):
                report.status = "runner_error"
                report.error = "Worker could not produce valid evidence. State may require reset; no API defect inferred."
            with self._lock:
                self._reports[job_id] = report
            return DispatchReceipt(job_id=job_id, review_id=job.review_id, revision=job.revision)
        finally:
            self._slots.release()
