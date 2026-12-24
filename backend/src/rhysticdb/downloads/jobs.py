"""Background download jobs, one at a time.

A job is a list of steps, and every step is one of our own command line tools
(`python -m rhysticdb.cli ...` or `python -m rhysticdb.meta ...`) run in a separate process.
That keeps the app quick while a big import runs, lets a job be cancelled by stopping its
process, and means the app and the command line do exactly the same thing. Jobs never overlap,
because SQLite allows only one writer at a time.
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from rhysticdb.config import settings

FINISHED = ("done", "failed", "cancelled")
KEEP_FINISHED = 20

_COUNT_RE = re.compile(r"\b(\d+)/(\d+) (?:files|requests)\b")
_BYTES_RE = re.compile(r"downloaded ([\d.,]+) (KB|MB) of ([\d.,]+) (KB|MB)")


@dataclass
class Step:
    title: str
    args: list[str]  # what comes after `python -m`
    optional: bool = False  # if it fails, note it and carry on


@dataclass
class Job:
    id: int
    key: str  # what it fetches, e.g. "archive:modern"; the same key is never queued twice
    title: str
    steps: list[Step]
    status: str = "queued"  # queued, running, done, failed or cancelled
    step: int = 0
    progress: float | None = None  # of the current step, 0..1, when the tool reports it
    log: deque[str] = field(default_factory=lambda: deque(maxlen=200))
    note: str | None = None  # why it failed, or what an optional step complained about
    started_at: str | None = None
    finished_at: str | None = None
    cancel_requested: bool = False

    @property
    def finished(self) -> bool:
        return self.status in FINISHED

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "key": self.key,
            "title": self.title,
            "status": self.status,
            "step": self.step + 1,
            "steps": [s.title for s in self.steps],
            "progress": self.progress,
            "line": self.log[-1] if self.log else None,
            "log": list(self.log),
            "note": self.note,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


def parse_progress(line: str) -> float | None:
    """How far a step is, from its output: "400/1600 files" or "downloaded 5 MB of 80 MB"."""
    if m := _COUNT_RE.search(line):
        done, total = int(m[1]), int(m[2])
    elif m := _BYTES_RE.search(line):
        unit = {"KB": 1, "MB": 1000}
        done = float(m[1].replace(",", "")) * unit[m[2]]
        total = float(m[3].replace(",", "")) * unit[m[4]]
    else:
        return None
    return min(done / total, 1.0) if total else None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _stop_tree(proc: subprocess.Popen) -> None:
    """Stop a step and everything it started (such as git)."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


class JobManager:
    def __init__(
        self,
        db_path: Path | None = None,
        on_finished: Callable[[Job], None] | None = None,
        command: Callable[[Step], list[str]] | None = None,
    ):
        self.db_path = db_path
        self.on_finished = on_finished
        self._command = command or (lambda s: [sys.executable, "-u", "-m", *s.args])
        self._lock = threading.RLock()
        self._jobs: list[Job] = []
        self._next_id = 1
        self._worker: threading.Thread | None = None
        self._proc: subprocess.Popen | None = None
        self._closed = False

    # Used by the API -----------------------------------------------------------

    def list(self) -> list[dict]:
        with self._lock:
            return [j.to_dict() for j in self._jobs]

    def pending(self, key: str) -> bool:
        with self._lock:
            return any(j.key == key and not j.finished for j in self._jobs)

    def busy_after(self, job: Job) -> bool:
        """True if more jobs are waiting behind this one."""
        with self._lock:
            return any(j.status == "queued" for j in self._jobs if j is not job)

    def submit(self, key: str, title: str, steps: list[Step]) -> Job:
        """Queue a job. Asking again for something already queued or running returns that job."""
        with self._lock:
            for j in self._jobs:
                if j.key == key and not j.finished:
                    return j
            job = Job(self._next_id, key, title, steps)
            self._next_id += 1
            self._jobs.append(job)
            old = [j for j in self._jobs if j.finished][:-KEEP_FINISHED]
            self._jobs = [j for j in self._jobs if j not in old]
            if self._worker is None and not self._closed:
                self._worker = threading.Thread(
                    target=self._work, name="rhysticdb-downloads", daemon=True
                )
                self._worker.start()
            return job

    def cancel(self, job_id: int) -> bool:
        """Stop a queued or running job. False if there is no such job or it already finished."""
        with self._lock:
            job = next((j for j in self._jobs if j.id == job_id and not j.finished), None)
            if job is None:
                return False
            job.cancel_requested = True
            if job.status == "queued":
                job.status, job.finished_at = "cancelled", _now()
            elif self._proc is not None:
                _stop_tree(self._proc)
            return True

    def shutdown(self) -> None:
        """Stop everything when the server stops, so no download keeps running without it."""
        with self._lock:
            self._closed = True
            for job in self._jobs:
                self.cancel(job.id)
            worker = self._worker
        if worker is not None:
            worker.join(timeout=10)

    def wait(self, timeout: float = 30) -> None:
        """Until the queue is empty (for tests)."""
        with self._lock:
            worker = self._worker
        if worker is not None:
            worker.join(timeout)

    # The worker thread -----------------------------------------------------------

    def _work(self) -> None:
        while True:
            with self._lock:
                job = next((j for j in self._jobs if j.status == "queued"), None)
                if job is None:
                    self._worker = None
                    return
                job.status, job.started_at = "running", _now()
            try:
                status = self._run(job)
            except Exception as e:  # noqa: BLE001  (a broken job must not stop the queue)
                status, job.note = "failed", str(e)
            if status == "cancelled":
                self._clean_up_git(job)
            with self._lock:
                job.status, job.finished_at, job.progress = status, _now(), None
            if self.on_finished is not None and not self._closed:
                try:
                    self.on_finished(job)
                except Exception as e:  # noqa: BLE001
                    job.log.append(f"After the download: {e}")

    def _run(self, job: Job) -> str:
        for i, step in enumerate(job.steps):
            job.step, job.progress = i, None
            code = self._run_step(job, step)
            if job.cancel_requested:
                return "cancelled"
            if code != 0:
                job.note = job.log[-1] if job.log else f"Stopped with exit code {code}"
                if not step.optional:
                    return "failed"
        return "done"

    def _run_step(self, job: Job, step: Step) -> int:
        env = {
            **os.environ,
            "PYTHONIOENCODING": "utf-8",
            "RHYSTICDB_DATA_DIR": str(settings.data_dir),
            "RHYSTICDB_DB_PATH": str(self.db_path or settings.db_path),
        }
        own_group = (
            {"creationflags": subprocess.CREATE_NO_WINDOW}
            if os.name == "nt"
            else {"start_new_session": True}
        )
        with self._lock:
            if job.cancel_requested:
                return 1
            proc = self._proc = subprocess.Popen(
                self._command(step),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,  # also turns the "\r" of progress lines into line ends
                encoding="utf-8",
                errors="replace",
                env=env,
                **own_group,
            )
        try:
            for raw in proc.stdout:
                self._read_line(job, raw.strip())
            return proc.wait()
        finally:
            proc.stdout.close()
            with self._lock:
                self._proc = None

    @staticmethod
    def _read_line(job: Job, line: str) -> None:
        if not line:
            return
        progress = parse_progress(line)
        if progress is not None:
            # Progress lines replace each other, so the log keeps the interesting ones.
            if job.progress is not None and job.log and parse_progress(job.log[-1]) is not None:
                job.log.pop()
            job.progress = progress
        job.log.append(line)

    @staticmethod
    def _clean_up_git(job: Job) -> None:
        """A stopped git leaves lock files behind that would block the next archive download."""
        if any("import-archive" in s.args for s in job.steps):
            from rhysticdb.meta import decklistcache

            decklistcache.clear_locks(settings.data_dir / "MTGODecklistCache")
