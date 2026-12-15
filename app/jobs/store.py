"""SQLite queue shared by independent submitters and one local scheduler.

Only metadata lives in SQLite. Scientific checkpoints live alongside the database;
Excel-controlled input/output paths are never rewritten.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import os
import sqlite3
import time
from uuid import uuid4

STAGES = ("lca", "simulation", "export")
TERMINAL = {"succeeded", "failed", "interrupted", "cancelled"}
DEFAULT_DB = Path(__file__).resolve().parents[2] / ".pelca-jobs" / "queue.sqlite3"


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class JobStore:
    def __init__(self, path: Path | None = None, *, timeout=30):
        path = path if path is not None else os.environ.get("PELCA_JOBS_DB", DEFAULT_DB)
        self.path = Path(path).expanduser().resolve()
        self.timeout = timeout
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.artifacts = self.path.parent / (self.path.name + ".jobs")
        self.artifacts.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    input_path TEXT NOT NULL, working_dir TEXT NOT NULL,
                    run_lca INTEGER NOT NULL, owner TEXT NOT NULL,
                    stage TEXT NOT NULL, status TEXT NOT NULL,
                    ready_order INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    attempt TEXT, cancel_requested INTEGER NOT NULL DEFAULT 0,
                    error TEXT, output_path TEXT, warnings TEXT,
                    started_at REAL, worker_pid INTEGER, timeout_error TEXT,
                    deleted_at TEXT
                );
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id INTEGER NOT NULL REFERENCES jobs(id),
                    stage TEXT NOT NULL, status TEXT NOT NULL,
                    created_at TEXT NOT NULL, message TEXT
                );
                CREATE INDEX IF NOT EXISTS jobs_ready
                    ON jobs(status, stage, ready_order);
            """)

        # Serialize upgrades when independent submitters open an older queue.
        with self.connect(write=True) as db:
            if "deleted_at" not in {row[1] for row in db.execute("PRAGMA table_info(jobs)")}:
                db.execute("ALTER TABLE jobs ADD COLUMN deleted_at TEXT")

    @contextmanager
    def connect(self, *, write=False):
        db = sqlite3.connect(self.path, timeout=self.timeout)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _event(db, job_id, stage, status, message=None):
        return db.execute(
            "INSERT INTO events(job_id,stage,status,created_at,message) VALUES(?,?,?,?,?)",
            (job_id, stage, status, now(), message),
        ).lastrowid

    def directory(self, job_id: int) -> Path:
        return self.artifacts / str(job_id)

    def submit(self, input_path: Path, *, run_lca=True, owner="") -> dict:
        path = Path(input_path).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Input file not found: {path}")
        if path.suffix.lower() not in {".xlsx", ".xlsm"}:
            raise ValueError("Input must be an .xlsx or .xlsm workbook")
        stage = "lca" if run_lca else "simulation"
        with self.connect(write=True) as db:
            stamp = now()
            job_id = db.execute(
                """INSERT INTO jobs(input_path,working_dir,run_lca,owner,stage,status,
                   created_at,updated_at) VALUES(?,?,?,?,?,'queued',?,?)""",
                (str(path), str(Path.cwd()), int(run_lca), owner, stage, stamp, stamp),
            ).lastrowid
            ticket = self._event(db, job_id, stage, "queued", "Request submitted")
            db.execute("UPDATE jobs SET ready_order=? WHERE id=?", (ticket, job_id))
        return self.get(job_id)

    def get(self, job_id: int) -> dict:
        with self.connect() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise ValueError(f"Unknown job: {job_id}")
        return dict(row)

    def list(self, *, limit=None, before_id=None, statuses=()) -> list[dict]:
        """List requests; bounded pages contain newest jobs first."""
        if limit is not None and limit < 1:
            raise ValueError("Page size must be positive")
        conditions, values = ["deleted_at IS NULL"], []
        if before_id is not None:
            conditions.append("id < ?")
            values.append(before_id)
        if statuses:
            conditions.append("status IN (" + ",".join("?" for _ in statuses) + ")")
            values.extend(statuses)
        sql = "SELECT * FROM jobs"
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        sql += " ORDER BY id " + ("DESC" if limit is not None else "ASC")
        if limit is not None:
            sql += " LIMIT ?"
            values.append(limit)
        with self.connect() as db:
            return [dict(row) for row in db.execute(sql, values)]

    def counts(self):
        with self.connect() as db:
            return {(row[0], row[1]): row[2] for row in db.execute(
                "SELECT status,stage,count(*) FROM jobs WHERE deleted_at IS NULL GROUP BY status,stage"
            )}

    def history(self, job_id: int, *, limit=100) -> list[dict]:
        self.get(job_id)
        with self.connect() as db:
            return [dict(row) for row in reversed(db.execute(
                "SELECT * FROM events WHERE job_id=? ORDER BY id DESC LIMIT ?", (job_id, limit)
            ).fetchall())]

    def claim(self, stage: str, limit: int, *, exclude=()) -> dict | None:
        """Atomically enforce capacity and claim the oldest ready stage."""
        if stage not in STAGES or limit < 1:
            raise ValueError("Invalid stage or capacity")
        with self.connect(write=True) as db:
            running = db.execute(
                "SELECT count(*) FROM jobs WHERE stage=? AND status='running'", (stage,)
            ).fetchone()[0]
            if running >= limit:
                return None
            row = db.execute(
                "SELECT * FROM jobs WHERE stage=? AND status='queued' ORDER BY ready_order LIMIT 1",
                (stage,),
            ).fetchone()
            # A previous stage can still be releasing its process lock. Keep
            # this request at the front rather than letting later ones pass it.
            if row is None or row["id"] in exclude:
                return None
            token = uuid4().hex
            started_at = time.time()
            db.execute(
                """UPDATE jobs SET status='running',attempt=?,updated_at=?,started_at=?,
                   worker_pid=NULL,timeout_error=NULL WHERE id=?""",
                (token, now(), started_at, row["id"]),
            )
            self._event(db, row["id"], stage, "running")
            result = dict(row)
            result.update(status="running", attempt=token, started_at=started_at,
                          worker_pid=None, timeout_error=None)
            return result

    def attach_worker(self, job_id: int, token: str, pid: int):
        with self.connect(write=True) as db:
            return bool(db.execute(
                "UPDATE jobs SET worker_pid=? WHERE id=? AND attempt=? AND status='running'",
                (pid, job_id, token),
            ).rowcount)

    def request_timeout(self, job_id: int, token: str, error: str):
        with self.connect(write=True) as db:
            changed = db.execute(
                """UPDATE jobs SET timeout_error=? WHERE id=? AND attempt=?
                   AND status='running' AND timeout_error IS NULL""", (error, job_id, token),
            ).rowcount
            if changed:
                stage = db.execute("SELECT stage FROM jobs WHERE id=?", (job_id,)).fetchone()[0]
                self._event(db, job_id, stage, "running", error)
            return bool(changed)

    def complete(self, job_id: int, token: str, *, output_path=None, warnings=None):
        with self.connect(write=True) as db:
            job = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if job["status"] != "running" or job["attempt"] != token:
                return False
            stage = job["stage"]
            self._event(db, job_id, stage, "completed")
            if job["timeout_error"]:
                status = "failed"
            elif job["cancel_requested"]:
                status = "cancelled"
            elif stage == "export":
                status = "succeeded"
            else:
                status = "queued"
                stage = STAGES[STAGES.index(stage) + 1]
            ticket = self._event(db, job_id, stage, status)
            db.execute(
                """UPDATE jobs SET stage=?,status=?,ready_order=?,updated_at=?,attempt=NULL,
                   output_path=COALESCE(?,output_path),warnings=COALESCE(?,warnings),error=? WHERE id=?""",
                (stage, status, ticket, now(), output_path, warnings, job["timeout_error"], job_id),
            )
            return True

    def fail(self, job_id: int, token: str, error: str, *, interrupted=False):
        with self.connect(write=True) as db:
            job = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if job["status"] != "running" or job["attempt"] != token:
                return False
            status = "interrupted" if interrupted else "failed"
            if job["timeout_error"]:
                status, error = "failed", job["timeout_error"]
            elif job["cancel_requested"]:
                status = "cancelled"
            db.execute(
                "UPDATE jobs SET status=?,error=?,updated_at=?,attempt=NULL WHERE id=?",
                (status, error, now(), job_id),
            )
            self._event(db, job_id, job["stage"], status, error)
            return True

    def cancel(self, job_id: int):
        with self.connect(write=True) as db:
            job = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if job is None or job["status"] not in {"queued", "running"}:
                raise ValueError("Only queued/running jobs can be cancelled")
            status = "cancelled" if job["status"] == "queued" else "running"
            db.execute(
                "UPDATE jobs SET cancel_requested=1,status=?,updated_at=? WHERE id=?",
                (status, now(), job_id),
            )
            self._event(db, job_id, job["stage"], status, "Cancellation requested")

    def retry(self, job_id: int):
        with self.connect(write=True) as db:
            job = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if job is None or job["deleted_at"] is not None or job["status"] not in {"failed", "interrupted", "cancelled"}:
                raise ValueError("Only failed/interrupted/cancelled jobs can be retried")
            ticket = self._event(db, job_id, job["stage"], "queued", "Retry requested")
            db.execute(
                """UPDATE jobs SET status='queued',cancel_requested=0,error=NULL,attempt=NULL,
                   timeout_error=NULL,started_at=NULL,worker_pid=NULL,
                   ready_order=?,updated_at=? WHERE id=?""", (ticket, now(), job_id),
            )

    def delete(self, job_id: int):
        """Hide a finished request without touching inputs, outputs, or checkpoints.

        Keep metadata for workers that committed their outcome just before the
        dispatcher reaps them. Physical cleanup remains explicit maintenance.
        """
        with self.connect(write=True) as db:
            job = db.execute("SELECT status,deleted_at FROM jobs WHERE id=?", (job_id,)).fetchone()
            if job is None or job["deleted_at"] is not None:
                raise ValueError("Unknown or already deleted job")
            if job["status"] not in TERMINAL:
                raise ValueError("Cancel the job and wait for it to finish before deleting it")
            db.execute("UPDATE jobs SET deleted_at=? WHERE id=?", (now(), job_id))
