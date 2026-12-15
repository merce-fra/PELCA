"""Shared computation locks, independent of queue and GUI entry points."""

from contextlib import contextmanager
import logging
import math
import os
from pathlib import Path
import time

from app.jobs.locks import LockBusy, process_lock

logger = logging.getLogger(__name__)


@contextmanager
def _waiting_lock(path: Path, timeout_variable: str, what: str):
    """Wait for a process lock; works between threads of one process too."""
    timeout = float(os.environ.get(timeout_variable, "21600"))
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError(f"{timeout_variable} must be finite and positive")
    deadline = time.monotonic() + timeout
    announced = False
    while True:
        # Enter the lock separately: exceptions from computation must propagate,
        # never be mistaken for a failed acquisition and repeat the calculation.
        lock = process_lock(path)
        try:
            lock.__enter__()
            break
        except LockBusy:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Timed out waiting for {what}: {path}")
            if not announced:
                logger.info("Waiting for another PELCA run to release %s: %s", what, path)
                announced = True
            time.sleep(min(0.1, max(0, deadline - time.monotonic())))
    try:
        yield
    finally:
        lock.__exit__(None, None, None)


@contextmanager
def brightway_resource(projects):
    """Serialize ACV calls sharing the same Brightway data directory.

    Brightway 2.4 exposes its installation directory on ProjectManager. Keeping
    the lock there also coordinates separate PELCA checkouts and queue files.
    """
    path = Path(projects._base_data_dir).resolve() / "pelca-lca.lock"
    with _waiting_lock(path, "PELCA_LCA_LOCK_TIMEOUT", "Brightway"):
        yield


@contextmanager
def output_resource(directory):
    """Serialize reads and writes of one results folder ("LCA result path").

    Several runs of the same workbook share their output files (LCA output.xlsx,
    LCIC output.xlsx, figures): writing them at the same time corrupts them.
    Do not nest two of these for the same folder in one thread.
    """
    path = Path(directory).resolve() / ".pelca-output.lock"
    with _waiting_lock(path, "PELCA_OUTPUT_LOCK_TIMEOUT", "the results folder"):
        yield
