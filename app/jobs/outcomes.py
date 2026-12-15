"""Durable worker receipts: reconcile a stage after a temporary database outage."""

import json
import errno
import os
from pathlib import Path


def sync_parent(path: Path):
    """Persist a rename on filesystems supporting directory fsync."""
    if os.name == "nt":
        return
    descriptor = os.open(path.parent, os.O_RDONLY)
    try:
        try:
            os.fsync(descriptor)
        except OSError as exc:
            if exc.errno not in {errno.EINVAL, errno.ENOTSUP}:
                raise
    finally:
        os.close(descriptor)


def atomic_json(path: Path, data):
    temporary = path.with_name(path.name + f".{os.getpid()}.tmp")
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(data, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        sync_parent(path)
    finally:
        temporary.unlink(missing_ok=True)


def read_outcome(store, job):
    try:
        data = json.loads((store.directory(job["id"]) / "outcome.json").read_text())
        if data.get("attempt") == job["attempt"] and isinstance(data.get("success"), bool):
            return data
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return None


def reconcile(store, job):
    outcome = read_outcome(store, job)
    if outcome is None:
        return False
    if outcome["success"]:
        store.complete(job["id"], job["attempt"], output_path=outcome.get("output_path"),
                       warnings=outcome.get("warnings"))
    else:
        store.fail(job["id"], job["attempt"], outcome.get("error", "Worker failed"))
    return True
