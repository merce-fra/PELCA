"""Health is inspectable even when the queue database cannot be opened."""

import json
from pathlib import Path
import time

from app.jobs.locks import LockBusy, process_lock


def health_path(database: Path) -> Path:
    return database.with_name(database.name + ".health.json")


def read_health(database: Path, *, max_age=30):
    data = {"status": "stopped", "queue": str(database), "healthy": False}
    lock = database.with_name(database.name + ".scheduler.lock")
    try:
        with process_lock(lock):
            return data
    except LockBusy:
        pass
    try:
        data.update(json.loads(health_path(database).read_text()))
        data["healthy"] = data["status"] == "running" and 0 <= time.time() - data["heartbeat"] <= max_age
        if time.time() - data["heartbeat"] > max_age:
            data["status"] = "unresponsive"
    except (OSError, ValueError, TypeError, KeyError):
        data.update(status="unavailable", healthy=False)
    return data
