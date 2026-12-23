"""Background job runner for the pipeline.

A single shared `JobQueue` (in-memory + a status JSON file per job) so the
web UI can poll progress without blocking a request, and so a 15-minute
transcription never holds a socket open.

The job is the pipeline's `run()` driver. The scheduler's 5 PM path does NOT
go through this queue - it shells out to `viralstudio.cli publish` directly.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .. import config


@dataclass
class Job:
    id: str
    url: str
    status: str = "queued"          # queued|running|done|error
    stage: str = ""
    progress: list[str] = field(default_factory=list)
    result: dict | None = None
    error: str = ""
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "url": self.url,
            "status": self.status,
            "stage": self.stage,
            "progress": self.progress,
            "result": self.result,
            "error": self.error,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }

    def save(self) -> None:
        p = _job_path(self.id)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")


def _job_path(job_id: str) -> Path:
    return config.DATA / "jobs" / f"{job_id}.json"


def read_job(job_id: str) -> dict | None:
    p = _job_path(job_id)
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


class JobQueue:
    """Threaded FIFO queue that runs pipeline jobs off the request path."""

    def __init__(self, max_workers: int = 2) -> None:
        self._lock = threading.Lock()
        self._threads: list[threading.Thread] = []
        self._max_workers = max_workers
        self._jobs: dict[str, Job] = {}

    def submit(self, url: str, clip_limit: int | None = None) -> Job:
        job = Job(id=uuid.uuid4().hex[:12], url=url)
        with self._lock:
            self._jobs[job.id] = job
        job.save()
        t = threading.Thread(target=self._run, args=(job, clip_limit), daemon=True)
        self._threads.append(t)
        t.start()
        return job

    def get(self, job_id: str) -> dict | None:
        with self._lock:
            j = self._jobs.get(job_id)
            return j.to_dict() if j else read_job(job_id)

    def submit_multi(self, items: list[dict]) -> dict:
        """Run several videos overnight. Dedupe guard: a URL that already
        has a running/queued job today, or whose batch already exists for
        today, is skipped instead of re-run (Feature 5's safety net).

        Returns {"job_ids": [...], "jobs": [Job...], "skipped": [url...]}.
        """
        import re
        from ..pipeline import queue as batchq

        def _vid(url: str) -> str:
            m = re.search(r"(?:v=|youtu\.be/|shorts/|embed/)([A-Za-z0-9_-]{11})", url)
            return m.group(1) if m else url

        # Already-done-or-running for today, by source video
        busy: set[str] = set()
        for j in self.all_active():
            busy.add(_vid(j["url"]))
        day_batches = batchq.batches_for_day()
        for b in day_batches:
            busy.add(_vid(b.get("source_url", "")))

        jobs_out: list[Job] = []
        skipped: list[str] = []
        seen: set[str] = set()
        for it in items:
            url = (it.get("url") or "").strip()
            limit = it.get("limit")
            key = _vid(url)
            if not url or key in seen:
                skipped.append(url or "(blank)")
                continue
            seen.add(key)
            if key in busy:
                skipped.append(url)
                continue
            jobs_out.append(self.submit(url, clip_limit=limit))
            busy.add(key)
        return {"job_ids": [j.id for j in jobs_out],
                "jobs": [j.to_dict() for j in jobs_out],
                "skipped": skipped}

    def all_active(self) -> list[dict]:
        """Jobs still queued/running in this process, plus the last 50 files
        that are active on disk (survives a restart)."""
        out = []
        with self._lock:
            for j in self._jobs.values():
                if j.status in ("queued", "running"):
                    out.append(j.to_dict())
        d = config.DATA / "jobs"
        if d.exists():
            for f in sorted(d.glob("*.json"), key=lambda p: p.stat().st_mtime,
                            reverse=True)[:50]:
                try:
                    j = json.loads(f.read_text(encoding="utf-8"))
                    if j.get("status") in ("queued", "running") and \
                       j["id"] not in {x["id"] for x in out}:
                        out.append(j)
                except (json.JSONDecodeError, OSError):
                    continue
        return out

    def _run(self, job: Job, clip_limit: int | None) -> None:
        from ..pipeline import run as pipeline_run

        job.status = "running"
        job.save()

        def progress(line: str) -> None:
            job.stage = line.split(" ")[0] if line else ""
            job.progress.append(line)
            job.save()

        try:
            result = pipeline_run.run(job.url, clip_limit=clip_limit, progress=progress)
            job.status = "done"
            job.result = {
                "count": result["count"],
                "pending_file": result["pending_file"],
                "ig_bundle": result["ig_bundle"],
            }
        except Exception as e:
            import traceback
            job.status = "error"
            job.error = f"{type(e).__name__}: {e}\n{traceback.format_exc()}"
        finally:
            job.finished_at = time.time()
            job.save()


# A single shared instance for the FastAPI app.
queue = JobQueue(max_workers=2)
