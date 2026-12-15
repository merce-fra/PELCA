"""Associate figure exports with their job, including queues created before manifests."""

from contextlib import contextmanager
import json
import logging
from pathlib import Path
import re

from app.jobs.outcomes import atomic_json


class FigureRecorder(logging.Handler):
    """Read structured exporter records without changing scientific exporters."""

    def __init__(self, root):
        super().__init__()
        self.root = Path(root).resolve()
        self.files = {}
        self.figure = -1

    def emit(self, record):
        kind = {"export_html": "html", "export_png": "png", "export_svg": "svg"}.get(record.funcName)
        if not kind or not record.args or not isinstance(record.args, tuple):
            return
        try:
            path = Path(record.args[0]).resolve()
            if not path.is_relative_to(self.root) or not path.is_file():
                return
            if kind == "html" or self.figure < 0:
                self.figure += 1
            self.files[path.relative_to(self.root).as_posix()] = f"figure-{self.figure}"
        except (OSError, TypeError, ValueError):
            return


@contextmanager
def record_figures(store, job, root):
    recorder = FigureRecorder(root)
    logger = logging.getLogger("app.io.export")
    logger.addHandler(recorder)
    try:
        yield
    finally:
        logger.removeHandler(recorder)
        atomic_json(store.directory(job["id"]) / "figures.json", {
            "version": 1, "job_id": job["id"], "root": str(recorder.root),
            "files": recorder.files,
        })


def figure_index(store, job):
    """Return relative figure paths, or None when no association is available.

    Legacy workers already logged each actual path after successful export. Read
    only a bounded tail of their normal log rotation; never infer ownership from
    a numeric filename suffix, which might be a legitimate scientific label.
    """
    root = Path(job["output_path"]).resolve()
    directory = store.directory(job["id"])
    manifest = directory / "figures.json"
    try:
        if manifest.stat().st_size <= 1024 * 1024:
            data = json.loads(manifest.read_text())
            if (data.get("version") == 1 and data.get("job_id") == job["id"]
                    and data.get("root") == str(root) and isinstance(data.get("files"), dict)):
                return {path: str(figure) for path, figure in data["files"].items()
                        if isinstance(path, str)}
    except (OSError, ValueError, AttributeError):
        pass
    files, figure = {}, -1
    for log in (directory / "worker.log.2", directory / "worker.log.1", directory / "worker.log"):
        try:
            with log.open("rb") as handle:
                handle.seek(max(0, log.stat().st_size - 2 * 1024 * 1024))
                lines = handle.read(2 * 1024 * 1024).decode("utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            match = re.search(r"\bINFO\s+(html|png|svg)\s*→\s*(.+)$", line)
            if not match:
                continue
            kind, raw = match.groups()
            path = Path(raw)
            if not path.is_absolute():
                path = Path(job["working_dir"]) / path
            path = path.resolve()
            if path.is_relative_to(root) and path.suffix.lower() == "." + kind:
                if kind == "html" or figure < 0:
                    figure += 1
                files[path.relative_to(root).as_posix()] = f"figure-{figure}"
    return files or None
