"""One isolated process for one stage. Started only by the scheduler."""

import argparse
import logging
import os
from pathlib import Path
import pickle
import sys
import time
import traceback

from app.jobs.locks import LockBusy, process_lock
from app.jobs.store import JobStore
from app.jobs.outcomes import atomic_json, read_outcome, sync_parent
from app.jobs.logs import RotatingStream
from app.jobs.artifacts import record_figures
from app.core.resources import output_resource


def save_checkpoint(path: Path, value):
    """Publish only complete checkpoints; interrupted writes remain unused."""
    temporary = path.with_suffix(".tmp")
    with temporary.open("wb") as handle:
        pickle.dump(value, handle, protocol=pickle.HIGHEST_PROTOCOL)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)
    sync_parent(path)


def load_checkpoint(path: Path):
    # These are private, locally generated queue artifacts, never user inputs.
    with path.open("rb") as handle:
        return pickle.load(handle)


def apply_memory_limit(limit_mb):
    """Bound virtual memory on Linux before importing the scientific engine."""
    if limit_mb is not None:
        if sys.platform != "linux" or limit_mb < 256:
            raise ValueError("Memory limits require Linux and at least 256 MiB")
        import resource
        limit = limit_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))


def execute(store: JobStore, job: dict):
    from app.core.runner import PelcaRunner, export_run_result

    directory = store.directory(job["id"])
    prepared = directory / "prepared.pkl"
    simulation = directory / "simulation.pkl"
    runner = PelcaRunner(job["input_path"], run_lca=bool(job["run_lca"]))
    output_path = None
    warnings = None
    if job["stage"] == "lca":
        config, lca = runner.prepare()
        save_checkpoint(prepared, (config, lca))
        output_path = str(config.output.lca_dir.resolve())
    elif job["stage"] == "simulation":
        if not prepared.exists() and not job["run_lca"]:
            save_checkpoint(prepared, runner.prepare())
        config, lca = load_checkpoint(prepared)
        save_checkpoint(simulation, runner.simulate(config, lca))
        output_path = str(config.output.lca_dir.resolve())
    elif job["stage"] == "export":
        config, lca = load_checkpoint(prepared)
        with record_figures(store, job, config.output.lca_dir):
            result = runner.finish(config, lca, load_checkpoint(simulation))
            with output_resource(config.output.lca_dir):
                warnings = "\n".join(export_run_result(result))
        output_path = str(config.output.lca_dir.resolve())
    else:
        raise ValueError(f"Unknown stage: {job['stage']}")
    atomic_json(directory / "outcome.json", {
        "attempt": job["attempt"], "success": True,
        "output_path": output_path, "warnings": warnings,
    })
    store.complete(job["id"], job["attempt"], output_path=output_path, warnings=warnings)
    # Large simulation arrays are no longer needed once all exports succeeded.
    if store.get(job["id"])["status"] == "succeeded":
        try:
            simulation.unlink(missing_ok=True)
        except OSError:
            logging.warning("Could not remove completed simulation checkpoint: %s", simulation)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--job-id", type=int, required=True)
    parser.add_argument("--attempt", required=True)
    parser.add_argument("--memory-limit-mb", type=int)
    parser.add_argument("--log-max-mb", type=int, default=10)
    parser.add_argument("--log-backups", type=int, default=2)
    args = parser.parse_args(argv)
    store = JobStore(args.db)
    directory = store.directory(args.job_id)
    directory.mkdir(parents=True, exist_ok=True)
    stream = RotatingStream(directory / "worker.log", max_bytes=args.log_max_mb * 1024 * 1024,
                            backups=args.log_backups)
    sys.stdout = sys.stderr = stream
    logging.basicConfig(level=logging.INFO, stream=stream,
                        format="%(asctime)s %(levelname)s %(message)s", force=True)
    # A previous stage may have committed its state just before releasing its
    # process lock. Wait for that tiny handoff instead of failing the next stage.
    while True:
        try:
            return run_locked(store, args.job_id, args.attempt, directory, args.memory_limit_mb)
        except LockBusy:
            time.sleep(0.05)


def run_locked(store, job_id, attempt, directory, memory_limit_mb=None):
    with process_lock(directory / "process.lock"):
        job = store.get(job_id)
        if job["attempt"] != attempt or job["status"] != "running":
            return 0  # An obsolete child must never perform a stage again.
        store.attach_worker(job_id, attempt, os.getpid())
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
        logging.getLogger("peewee").setLevel(logging.WARNING)
        try:
            apply_memory_limit(memory_limit_mb)
            execute(store, job)
        except Exception:
            error = traceback.format_exc()
            logging.exception("Job %s failed during %s", job["id"], job["stage"])
            # A completed calculation must not become a failed receipt merely
            # because SQLite was temporarily unavailable at the commit boundary.
            if read_outcome(store, job) is None:
                try:
                    atomic_json(directory / "outcome.json", {
                        "attempt": attempt, "success": False, "error": error,
                    })
                except OSError:
                    logging.exception("Cannot persist failure receipt")
                try:
                    store.fail(job["id"], attempt, error)
                except Exception:
                    logging.exception("Database unavailable; dispatcher will reconcile the receipt")
            return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
