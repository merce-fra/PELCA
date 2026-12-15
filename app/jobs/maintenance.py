"""Explicit retention of internal job artifacts; Excel outputs are never touched."""

from datetime import datetime, timedelta, timezone

from app.jobs.locks import LockBusy, process_lock


def clean_jobs(store, *, older_than_days=30, apply=False, discard_unsuccessful=False):
    if older_than_days < 0:
        raise ValueError("Retention age must not be negative")
    cutoff = (datetime.now(timezone.utc) - timedelta(days=older_than_days)).isoformat(timespec="milliseconds")
    statuses = ("succeeded", "failed", "interrupted", "cancelled") if discard_unsuccessful else ("succeeded",)
    report = {"eligible": [], "removed": [], "skipped": [], "errors": {}}
    # Maintenance must not race a new stage claim or a dispatcher startup.
    with process_lock(store.path.with_name(store.path.name + ".scheduler.lock")):
        with store.connect() as db:
            rows = db.execute(
                "SELECT id FROM jobs WHERE updated_at < ? AND status IN ("
                + ",".join("?" for _ in statuses) + ") ORDER BY id", (cutoff, *statuses),
            ).fetchall()
        for row in rows:
            job_id = row[0]
            report["eligible"].append(job_id)
            if not apply:
                continue
            directory = store.directory(job_id)
            try:
                if directory.is_symlink():
                    raise ValueError("Refusing to clean a symlinked job directory")
                with process_lock(directory / "process.lock"):
                    with store.connect(write=True) as db:
                        # A CLI retry can arrive while the dispatcher is stopped.
                        # Recheck under the write transaction before deleting.
                        current = db.execute("SELECT status,updated_at FROM jobs WHERE id=?", (job_id,)).fetchone()
                        if current is None or current[0] not in statuses or current[1] >= cutoff:
                            report["skipped"].append(job_id)
                            continue
                        # Remove only files owned by this feature. Inputs and
                        # unexpected files remain intact even inside this folder.
                        owned = {"prepared.pkl", "simulation.pkl", "prepared.tmp", "simulation.tmp",
                                 "worker.log", "bootstrap.log", "outcome.json", "figures.json"}
                        for entry in directory.iterdir():
                            rotated = entry.name.startswith("worker.log.") and entry.name.rsplit(".", 1)[-1].isdigit()
                            temporary = entry.name.startswith("outcome.json.") and entry.name.endswith(".tmp")
                            if (entry.name in owned or rotated or temporary) and (entry.is_file() or entry.is_symlink()):
                                entry.unlink()
                        db.execute("DELETE FROM events WHERE job_id=?", (job_id,))
                        db.execute("DELETE FROM jobs WHERE id=?", (job_id,))
                report["removed"].append(job_id)
            except LockBusy:
                report["skipped"].append(job_id)
            except (OSError, ValueError) as exc:
                report["errors"][job_id] = str(exc)
    return report
