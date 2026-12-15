"""Lightweight queue CLI: status/submit do not import scientific libraries."""

import argparse
import getpass
import json
import logging
import os
from pathlib import Path
import sqlite3
import time

from app.jobs.locks import LockBusy
from app.jobs.store import DEFAULT_DB, JobStore, TERMINAL


def wait_for_job(store: JobStore, job_id: int) -> int:
    previous = None
    while True:
        job = store.get(job_id)
        state = (job["status"], job["stage"], job["cancel_requested"])
        if state != previous:
            print(f"Job {job_id}: {job['status']} ({job['stage']})", flush=True)
            previous = state
        if job["status"] in TERMINAL:
            if job["output_path"]:
                print(f"Results: {job['output_path']}")
            if job["error"]:
                print(job["error"])
            return 0 if job["status"] == "succeeded" else 3
        time.sleep(0.5)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="PELCA persistent FIFO job queue")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("submit", "Submit one request"), ("status", "List jobs or inspect one job"),
        ("work", "Serve the queue"), ("wait", "Wait for one request to finish"),
        ("cancel", "Cancel at the next stage boundary"), ("retry", "Retry the last stage"),
        ("health", "Check dispatcher health without opening SQLite"),
        ("delete", "Hide a finished job from the list (files are kept)"),
        ("clean", "Preview or apply retention of internal job data"),
    ):
        cmd = commands.add_parser(name, help=help_text)
        cmd.add_argument("--db", type=Path, help="Shared queue database (or PELCA_JOBS_DB)")
        if name == "submit":
            cmd.add_argument("-i", "--input", type=Path, required=True)
            cmd.add_argument("-t", "--lcic-only", action="store_true")
            cmd.add_argument("--owner", default=getpass.getuser(), help="Informational user label")
            cmd.add_argument("--wait", action="store_true", help="Wait after submitting; requires a running worker")
        elif name == "status":
            cmd.add_argument("job_id", type=int, nargs="?")
            cmd.add_argument("--json", action="store_true", help="Machine-readable state and history")
            cmd.add_argument("--limit", type=int, default=100, help="Maximum requests per page")
            cmd.add_argument("--before-id", type=int, help="List older requests before this identifier")
        elif name == "work":
            cmd.add_argument("--simulations", type=int, default=1, help="Concurrent simulation slots")
            cmd.add_argument("--once", action="store_true", help="Drain queued requests, then exit")
            cmd.add_argument("--memory-limit-mb", type=int,
                             help="Linux only: per-stage virtual memory limit in MiB (at least 256)")
            cmd.add_argument("--min-free-space-mb", type=int, default=256,
                             help="Pause new stages below this disk reserve in MiB")
            cmd.add_argument("--log-max-mb", type=int, default=10, help="Maximum size of each Python log file")
            cmd.add_argument("--log-backups", type=int, default=2, help="Rotated log backups per job")
            for stage, default in (("lca", 21600), ("simulation", 21600), ("export", 3600)):
                cmd.add_argument(f"--{stage}-timeout", type=float, default=default,
                                 help=f"Maximum {stage} duration in seconds (default: {default})")
        elif name == "health":
            cmd.add_argument("--json", action="store_true")
        elif name == "clean":
            cmd.add_argument("--older-than-days", type=int, default=30)
            cmd.add_argument("--apply", action="store_true", help="Delete the eligible internal data; default is preview")
            cmd.add_argument("--discard-unsuccessful", action="store_true", help="Also discard unsuccessful jobs and their retry checkpoints")
        else:
            cmd.add_argument("job_id", type=int)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        if args.command == "health":
            from app.jobs.health import read_health
            database = Path(args.db or os.environ.get("PELCA_JOBS_DB", DEFAULT_DB)).expanduser().resolve()
            health = read_health(database)
            print(json.dumps(health, indent=2) if args.json else
                  f"Queue {database}: {health['status']}" + (f" — {health['error']}" if health.get("error") else ""))
            return 0 if health["healthy"] else 3
        store = JobStore(args.db)
        if args.command == "submit":
            job = store.submit(args.input, run_lca=not args.lcic_only, owner=args.owner)
            print(f"Job {job['id']} queued ({job['stage']}). Queue: {store.path}", flush=True)
            if args.wait:
                return wait_for_job(store, job["id"])
        elif args.command == "status":
            jobs = store.list(limit=args.limit, before_id=args.before_id) if args.job_id is None else [store.get(args.job_id)]
            if args.json:
                if args.job_id is not None:
                    jobs[0]["history"] = store.history(args.job_id)
                print(json.dumps(jobs, indent=2))
            elif args.job_id is None:
                print("ID\tSTATUS\tSTAGE\tOWNER\tINPUT")
                for job in jobs:
                    status = job["status"] + (" (cancelling)" if job["cancel_requested"] and job["status"] == "running" else "")
                    print(f"{job['id']}\t{status}\t{job['stage']}\t{job['owner']}\t{job['input_path']}")
            else:
                job = jobs[0]
                print(json.dumps(job, indent=2))
                print(f"Log: {store.directory(job['id']) / 'worker.log'}")
                print(f"Startup/native log: {store.directory(job['id']) / 'bootstrap.log'}")
                for event in store.history(job["id"]):
                    print(f"{event['created_at']}  {event['stage']}  {event['status']}  {event['message'] or ''}")
        elif args.command == "work":
            from app.jobs.scheduler import Scheduler
            Scheduler(store, simulations=args.simulations, timeouts={
                stage: getattr(args, stage + "_timeout") for stage in ("lca", "simulation", "export")
            }, memory_limit_mb=args.memory_limit_mb, min_free_space_mb=args.min_free_space_mb,
                log_max_mb=args.log_max_mb, log_backups=args.log_backups).run(once=args.once)
        elif args.command == "wait":
            return wait_for_job(store, args.job_id)
        elif args.command == "cancel":
            store.cancel(args.job_id)
            print(f"Cancellation requested for job {args.job_id}")
        elif args.command == "retry":
            store.retry(args.job_id)
            print(f"Job {args.job_id} queued again")
        elif args.command == "delete":
            store.delete(args.job_id)
            print(f"Job {args.job_id} removed from the list; inputs and results are kept")
        elif args.command == "clean":
            from app.jobs.maintenance import clean_jobs
            report = clean_jobs(store, older_than_days=args.older_than_days, apply=args.apply,
                                discard_unsuccessful=args.discard_unsuccessful)
            print(json.dumps(report, indent=2))
            return 3 if report["errors"] else 0
    except KeyboardInterrupt:
        return 130  # Interrupting a waiter never cancels its job.
    except (OSError, sqlite3.Error, ValueError, LockBusy) as exc:
        logging.error("%s", exc)
        return 2
    return 0
