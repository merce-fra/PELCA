#!/usr/bin/env python3
"""PELCA CLI — headless runner.

Run a full PELCA analysis (LCA + LCIC) or lcic-only from the
terminal and export figures and numpy arrays.

Main entry point: ``main()``.

Usage:
    python main_cli.py -i "PELCA datasets/E-Fuse/PELCA_v2.0.0_Efuse.xlsm"
    python main_cli.py -i mydata.xlsx --lcic-only
    python main_cli.py -i mydata.xlsx -v
    python main_cli.py jobs submit -i mydata.xlsx
    python main_cli.py jobs work
    python main_cli.py jobs status

Exit codes:
    0  success
    2  invalid arguments or missing input file
    3  runtime error raised by the pipeline
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

logger = logging.getLogger(__name__)


def _parse_args(argv: list[str]) -> argparse.Namespace:
    if not argv:
        argv = ["--help"]
    p = argparse.ArgumentParser(
        description=(
            "Run PELCA headlessly (no GUI). Default: full LCA + LCIC. "
            "Use --lcic-only to skip LCA when LCA outputs already exist. "
            "For the shared queue, use: main_cli.py jobs --help."
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument(
        "-i",
        "--input",
        required=True,
        type=Path,
        help="Input Excel path (.xlsx/.xlsm).",
    )
    p.add_argument(
        "-t",
        "--lcic-only",
        action="store_true",
        help="Run only the LCIC phase (skip LCA).",
    )
    p.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Verbose logging output.",
    )
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Run the CLI pipeline and return an exit code.

    Args:
        argv: Argument list. Defaults to ``sys.argv[1:]``.

    Returns:
        0 on success, 2 for bad arguments or missing file, 3 for pipeline errors.
    """
    arguments = list(argv) if argv is not None else sys.argv[1:]
    if arguments and arguments[0] == "jobs":
        from app.jobs.cli import main as jobs_main
        return jobs_main(arguments[1:])

    args = _parse_args(arguments)
    from app.core.resources import output_resource
    from app.core.runner import PelcaRunner, export_run_result

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(name)s — %(message)s",
    )
    # Silence peewee (brightway2 ORM) and other chatty third-party loggers.
    logging.getLogger("peewee").setLevel(logging.WARNING)
    logging.getLogger("bw2data").setLevel(logging.WARNING)
    logging.getLogger("bw2calc").setLevel(logging.WARNING)

    input_path: Path = args.input.expanduser().resolve()
    if not input_path.exists():
        logger.error("File not found: %s", input_path)
        return 2

    run_lca = not args.lcic_only
    logger.info("Mode: %s", "full LCA + LCIC" if run_lca else "LCIC only")

    try:
        result = PelcaRunner(str(input_path), run_lca=run_lca).run()
    except Exception as exc:
        logger.exception("Pipeline failed: %s", exc)
        return 3

    try:
        with output_resource(result["config"].output.lca_dir):
            export_run_result(result)
    except Exception as exc:
        logger.exception("Export failed: %s", exc)
        return 3

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
