"""Small thread-safe job manager for GUI background operations."""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass
from typing import Callable, Dict


@dataclass
class Job:
    job_id: str
    name: str
    cancel_requested: bool = False
    thread: threading.Thread | None = None


class JobManager:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._jobs: Dict[str, Job] = {}

    def submit(
        self,
        name: str,
        target: Callable[[], object],
        *,
        on_success: Callable[[object], None] | None = None,
        on_error: Callable[[BaseException], None] | None = None,
        on_complete: Callable[[], None] | None = None,
        daemon: bool = True,
    ) -> str:
        job_id = uuid.uuid4().hex
        job = Job(job_id=job_id, name=name)
        with self._lock:
            self._jobs[job_id] = job

        def runner() -> None:
            try:
                result = target()
                if on_success is not None:
                    on_success(result)
            except BaseException as exc:
                if on_error is not None:
                    on_error(exc)
            finally:
                if on_complete is not None:
                    on_complete()
                with self._lock:
                    self._jobs.pop(job_id, None)

        thread = threading.Thread(target=runner, name=f"tr-manager:{name}", daemon=daemon)
        job.thread = thread
        thread.start()
        return job_id

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return False
            job.cancel_requested = True
            return True

    def is_cancelled(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            return bool(job and job.cancel_requested)

    def active_count(self) -> int:
        with self._lock:
            return len(self._jobs)

    def active_names(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(job.name for job in self._jobs.values())

    def cancel_all(self) -> None:
        with self._lock:
            for job in self._jobs.values():
                job.cancel_requested = True
