"""Let Kaleido (PNG/SVG export of Plotly figures) work from folders with accents.

Kaleido 0.2 receives the path of ``plotly.min.js`` on its command line and
rejects it when the path contains non-ASCII characters (for example a PELCA
installation under ``.../Dépôts/...``): every image export then fails with
"--plotlyjs argument is not a valid URL or file path". Giving the same file as
a percent-encoded ``file://`` URL keeps it ASCII and works on every platform.
"""

from __future__ import annotations

import logging
from pathlib import Path

logger = logging.getLogger(__name__)


def fix_kaleido_paths() -> None:
    """Rewrite Plotly's Kaleido plotly.js path as a URL when it is not ASCII."""
    try:
        from plotly.io._kaleido import scope
    except ImportError:
        return
    path = getattr(scope, "plotlyjs", None) if scope is not None else None
    if not path or path.isascii() or "://" in path:
        return
    try:
        scope.plotlyjs = Path(path).resolve().as_uri()
    except (OSError, ValueError) as exc:  # keep Plotly's default behaviour
        logger.debug("Cannot convert the plotly.js path for Kaleido: %s", exc)
