"""FIFO stage dispatcher; independent submissions remain possible while it runs."""

import logging
import math
import os
from pathlib import Path
import signal
import shutil
import sqlite3
import subprocess
import sys
import time

from app.jobs.locks import LockBusy, process_lock
from app.jobs.store import JobStore, STAGES
from app.jobs.outcomes import atomic_json, read_outcome, reconcile
from app.jobs.health import health_path

logger = logging.getLogger(__name__)


class Scheduler:
    def __init__(self, store: JobStore, *, simulations=1, poll_interval=0.5, timeouts=None,
                 memory_limit_mb=None, min_free_space_mb=256, log_max_mb=10, log_backups=2):
        if simulations < 1 or poll_interval <= 0 or not math.isfinite(poll_interval):
            raise ValueError("Simulations and poll interval must be positive")
        self.store = store
        # The dispatcher must return to its watchdog promptly if SQLite is busy.
        self.store.timeout = min(self.store.timeout, 1.0)
        self.limits = {"lca": 1, "simulation": simulations, "export": 1}
        self.poll_interval = poll_interval
        self.children = {}
        self.worker_meta = {}
        self.orphans = {}
        self.timeout_reasons = {}
        self.stopping = False
        self.timeouts = {"lca": 21600, "simulation": 21600, "export": 3600}
        self.timeouts.update(timeouts or {})
        if any(value <= 0 or not math.isfinite(value) for value in self.timeouts.values()):
            raise ValueError("Stage timeouts must be finite and positive")
        self.terminating = {}
        self.memory_limit_mb = memory_limit_mb
        if min_free_space_mb < 0 or log_max_mb < 1 or log_backups < 0:
            raise ValueError("Invalid disk reserve or log rotation limits")
        self.min_free_space_mb = min_free_space_mb
        self.log_max_mb, self.log_backups = log_max_mb, log_backups
        self.paused_reason = None
        self._last_health = 0
        self._health_status = None
        if memory_limit_mb is not None:
            if sys.platform != "linux":
                raise ValueError("Per-stage memory limits require Linux; use OS service limits on this platform")
            if memory_limit_mb < 256:
                raise ValueError("Memory limit must be at least 256 MiB")

    def _launch(self, job):
        directory = self.store.directory(job["id"])
        directory.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        root = str(Path(__file__).resolve().parents[2])
        env["PYTHONPATH"] = root + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONUNBUFFERED"] = "1"
        # Bound native BLAS/OpenMP threading as well as the number of jobs.
        for name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
            env.setdefault(name, "1")
        # Windows cannot rename a log held by inherited native descriptors.
        with (directory / "bootstrap.log").open("ab") as log:
            command = [sys.executable, "-m", "app.jobs.worker", "--db", str(self.store.path),
                       "--job-id", str(job["id"]), "--attempt", job["attempt"],
                       "--log-max-mb", str(self.log_max_mb), "--log-backups", str(self.log_backups)]
            if self.memory_limit_mb is not None:
                command.extend(["--memory-limit-mb", str(self.memory_limit_mb)])
            process = subprocess.Popen(
                command,
                cwd=job["working_dir"], env=env, stdout=log, stderr=subprocess.STDOUT,
                # A terminal Ctrl+C stops dispatch, not an ACV half way through.
                start_new_session=(os.name != "nt"),
                creationflags=(subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0),
            )
        self.children[job["id"]] = (process, job["attempt"])
        self.worker_meta[job["id"]] = dict(job)
        logger.info("Job %s: starting %s", job["id"], job["stage"])

    def _reap(self):
        for job_id, (process, token) in list(self.children.items()):
            code = process.poll()
            if code is not None:
                job = self.store.get(job_id)
                reason = self.timeout_reasons.get((job_id, token))
                if reason:
                    self.store.request_timeout(job_id, token, reason)
                    job = self.store.get(job_id)
                if job["timeout_error"] and os.name != "nt":
                    # The parent can exit before a renderer which ignored TERM.
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except OSError as exc:
                        logger.debug("Process group already gone or unavailable: %s", exc)
                # Normal workers have already committed their next state.
                if job["status"] == "running" and job["attempt"] == token:
                    if not reconcile(self.store, job):
                        self.store.fail(job_id, token, f"Worker exited without completing the stage (code {code})")
                del self.children[job_id]
                self.worker_meta.pop(job_id, None)
                self.timeout_reasons.pop((job_id, token), None)
                self.terminating.pop((job_id, token), None)

    def _signal_worker(self, job, pid):
        first = self.terminating.get((job["id"], job["attempt"]))
        force = first is not None and time.monotonic() - first >= 3
        if first is not None and not force:
            return
        try:
            if os.name == "nt":
                result = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                                        capture_output=True, timeout=5, check=False)
                if result.returncode:
                    logger.warning("Cannot terminate job %s: %s", job["id"], result.stderr)
            else:
                os.killpg(pid, signal.SIGKILL if force else signal.SIGTERM)
            self.terminating.setdefault((job["id"], job["attempt"]), time.monotonic())
        except ProcessLookupError:
            pass
        except (OSError, subprocess.SubprocessError) as exc:
            logger.error("Cannot stop job %s; will retry: %s", job["id"], exc)

    def _watch_local(self):
        """Local deadlines remain enforceable during a database outage."""
        for job_id, (process, token) in self.children.items():
            job = self.worker_meta.get(job_id)
            if job is None or process.poll() is not None:
                continue
            timeout = self.timeouts[job["stage"]]
            if time.time() - job["started_at"] < timeout:
                continue
            receipt = read_outcome(self.store, job)
            if receipt is not None:
                continue  # Computation finished; only its database commit awaits.
            reason = f"Stage {job['stage']} exceeded its {timeout:g}s timeout"
            self.timeout_reasons[(job_id, token)] = reason
            self._signal_worker(job, process.pid)
        for job in self.orphans.values():
            if job["worker_pid"] is None or job["started_at"] is None:
                continue
            timeout = self.timeouts[job["stage"]]
            if time.time() - job["started_at"] < timeout or read_outcome(self.store, job) is not None:
                continue
            try:
                with process_lock(self.store.directory(job["id"]) / "process.lock"):
                    continue  # Never signal a PID after its owner released the lock.
            except LockBusy:
                self.timeout_reasons[(job["id"], job["attempt"])] = (
                    f"Stage {job['stage']} exceeded its {timeout:g}s timeout"
                )
                self._signal_worker(job, job["worker_pid"])
            except OSError as exc:
                logger.warning("Cannot verify orphan job %s ownership: %s", job["id"], exc)

    def _active_without_database(self):
        if any(process.poll() is None for process, _ in self.children.values()):
            return True
        for job in self.orphans.values():
            try:
                with process_lock(self.store.directory(job["id"]) / "process.lock"):
                    pass
            except (LockBusy, OSError):
                return True
        return False

    def _expire(self):
        """Stop hung stages and their subprocesses without freeing their slot early."""
        jobs = self.store.list(statuses=("running",))
        active = {(job["id"], job["attempt"]) for job in jobs}
        self.terminating = {key: stamp for key, stamp in self.terminating.items() if key in active}
        for job in jobs:
            if job["status"] != "running" or job["started_at"] is None:
                continue
            timeout = self.timeouts[job["stage"]]
            if time.time() - job["started_at"] < timeout and not job["timeout_error"]:
                continue
            if read_outcome(self.store, job) is not None:
                reconcile(self.store, job)
                continue
            reason = f"Stage {job['stage']} exceeded its {timeout:g}s timeout"
            self.store.request_timeout(job["id"], job["attempt"], reason)
            current = self.store.get(job["id"])
            if current["status"] != "running" or current["attempt"] != job["attempt"]:
                continue
            child = self.children.get(job["id"])
            pid = child[0].pid if child else job["worker_pid"]
            if pid is None:
                continue
            # Only target an orphan if it still owns its job's process lock.
            if child is None:
                try:
                    with process_lock(self.store.directory(job["id"]) / "process.lock"):
                        continue
                except LockBusy:
                    pass
            if child is None or child[0].poll() is None:
                self._signal_worker(job, pid)

    def _recover(self):
        """Adopt live orphan workers; mark dead ones interrupted for explicit retry."""
        live = {}
        for job in self.store.list(statuses=("running",)):
            if job["status"] != "running" or job["id"] in self.children:
                continue
            reason = self.timeout_reasons.get((job["id"], job["attempt"]))
            if reason:
                self.store.request_timeout(job["id"], job["attempt"], reason)
            try:
                with process_lock(self.store.directory(job["id"]) / "process.lock"):
                    if not reconcile(self.store, job):
                        self.store.fail(
                            job["id"], job["attempt"],
                            "Worker interrupted; retry to restart this stage from its input checkpoint",
                            interrupted=True,
                        )
            except LockBusy:
                live[job["id"]] = job
        self.orphans = live

    def tick(self):
        self._watch_local()
        self._reap()
        self._recover()
        self._expire()
        free = shutil.disk_usage(self.store.artifacts).free
        if free < self.min_free_space_mb * 1024 * 1024:
            self.paused_reason = f"Free disk space below {self.min_free_space_mb} MiB; dispatch paused"
            return
        self.paused_reason = None
        for stage in reversed(STAGES):
            if self.stopping:
                break
            # Avoid an unbounded backlog of large simulation checkpoints.
            if stage == "simulation":
                counts = self.store.counts()
                backlog = sum(counts.get((status, "export"), 0) for status in ("queued", "running"))
                if backlog >= self.limits["simulation"] + 1:
                    continue
            for _ in range(self.limits[stage]):
                job = self.store.claim(stage, self.limits[stage], exclude=self.children)
                if job is None:
                    break
                try:
                    self._launch(job)
                except Exception as exc:
                    logger.exception("Cannot launch job %s", job["id"])
                    self.store.fail(job["id"], job["attempt"], str(exc))

    def _write_health(self, status, error=None):
        if status == self._health_status and time.monotonic() - self._last_health < 5:
            return
        self._health_status, self._last_health = status, time.monotonic()
        try:
            atomic_json(health_path(self.store.path), {
                "status": status, "error": error, "heartbeat": time.time(),
                "pid": os.getpid(), "queue": str(self.store.path),
            })
        except OSError as exc:
            logger.error("Cannot write queue health: %s", exc)

    def run(self, *, once=False):
        """Serve continuously, or drain until idle. SIGINT/SIGTERM stop new stages.

        Running stages are allowed to complete, leaving subsequent stages queued.
        """
        def stop(signum, frame):
            self.stopping = True
            logger.info("Stopping dispatch; waiting for active stages to finish")

        lock = self.store.path.with_name(self.store.path.name + ".scheduler.lock")
        with process_lock(lock):
            previous = {sig: signal.signal(sig, stop) for sig in (signal.SIGINT, signal.SIGTERM)}
            try:
                logger.info("Serving queue %s (simulation slots: %s)",
                            self.store.path, self.limits["simulation"])
                while True:
                    try:
                        self.tick()
                        counts = self.store.counts()
                    except (sqlite3.Error, OSError) as exc:
                        logger.warning("Queue unavailable; dispatch paused: %s", exc)
                        self._write_health("paused", str(exc))
                        self._watch_local()
                        if self.stopping and not self._active_without_database():
                            break
                        time.sleep(min(5, self.poll_interval * 4))
                        continue
                    self._write_health("stopping" if self.stopping else
                                       "paused" if self.paused_reason else "running", self.paused_reason)
                    active = bool(self.children) or any(n for (s, _), n in counts.items() if s == "running")
                    pending = any(n for (s, _), n in counts.items() if s == "queued")
                    if (self.stopping and not active) or (once and not active and not pending):
                        break
                    time.sleep(self.poll_interval)
            finally:
                self._write_health("stopped")
                for sig, handler in previous.items():
                    signal.signal(sig, handler)
