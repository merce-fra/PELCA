"""Pipeline orchestrator: runs a full PELCA computation.

Exposes ``PelcaRunner``, which chains all pipeline steps in sequence:
Excel parsing, LCA (computed or loaded), LCIC simulation, export of summary
files and configuration, and Plotly figure generation.

``PelcaRunner`` can be called from the CLI, a test, or wrapped in a ``QThread`` for the GUI.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from app.core.config import PelcaConfig
from app.core.lca import LcaResult, lca_generator
from app.core.resources import output_resource
from app.core.simulation import SimulationResult, run_simulation
from app.io.export import (
    export_config,
    export_html,
    export_lcic_summary,
    export_numpy,
    export_png,
    export_svg,
)
from app.io.lca_io import export_lca_result, read_lca_output
from app.io.plots import PlotBuilder
from app.io.reader import ExcelInputReader

logger = logging.getLogger(__name__)


class PelcaRunner:
    """Orchestrates a full PELCA computation pipeline.

    Reads the input Excel, optionally runs the brightway2 LCA, then runs the
    Staircase simulation and produces the figures. Pure Python — no Qt, no
    signals — so it can be called from a CLI, a test, or wrapped in a Qt
    worker for the GUI.

    Args:
        input_path: Path to the input ``.xlsx``/``.xlsm`` file.
        run_lca: If ``True``, run the brightway2 LCA before the simulation.
            If ``False``, the LCA output Excel must already exist.
    """

    def __init__(self, input_path: str, run_lca: bool = False) -> None:
        self.input_path: str = input_path
        self.run_lca: bool = run_lca

    def prepare(self) -> tuple[PelcaConfig, LcaResult]:
        """Read the workbook and compute (or load) LCA; no simulation yet."""
        logger.info("Processing file: %s", self.input_path)
        config = ExcelInputReader.from_excel(path=Path(self.input_path))
        # Runs of the same workbook share their results folder: reads and writes
        # take turns there, the calculations themselves stay parallel.
        if self.run_lca:
            lca_result = lca_generator(Path(self.input_path), config)
            with output_resource(config.output.lca_dir):
                export_lca_result(lca_result, config)
        else:
            with output_resource(config.output.lca_dir):
                lca_result = read_lca_output(path=config.output.lca_file, config=config)
        return config, lca_result

    @staticmethod
    def simulate(config: PelcaConfig, lca_result: LcaResult) -> SimulationResult:
        """Run only the Monte Carlo simulation."""
        return run_simulation(lca_result, config)

    @staticmethod
    def finish(
        config: PelcaConfig, lca_result: LcaResult, simulation_result: SimulationResult
    ) -> dict[str, Any]:
        """Write summaries and build figures, shared by direct and queued runs."""
        with output_resource(config.output.lca_dir):
            export_lcic_summary(simulation_result, lca_result, config)
            export_config(config, config.output.lca_dir)
        figs = PlotBuilder(config, lca_result, simulation_result).run(show=False)
        return {
            "plots": figs,
            "env_result": simulation_result.environmental,
            "eco_result": simulation_result.economic,
            "config": config,
        }

    def run(self) -> dict[str, Any]:
        """Execute the pipeline and return results.

        Returns:
            A dict with the following keys:

            - ``plots``: list of ``{"title": str, "plot": Figure}`` dicts.
            - ``env_result``: :class:`~app.core.simulation.EnvironmentalResult`.
            - ``eco_result``: :class:`~app.core.simulation.EconomicResult`.
            - ``config``: :class:`~app.core.config.PelcaConfig`.
        """
        config, lca_result = self.prepare()
        return self.finish(config, lca_result, self.simulate(config, lca_result))


def export_run_result(result: dict[str, Any]) -> list[str]:
    """Export headless figures/arrays; return non-fatal figure export warnings."""
    config = result["config"]
    env = result["env_result"]
    warnings = []
    for entry in result["plots"]:
        try:
            export_html(entry["plot"], entry["title"], config.output.plot_dir)
            export_png(entry["plot"], entry["title"], config.output.plot_dir)
            export_svg(entry["plot"], entry["title"], config.output.plot_dir)
        except Exception as exc:
            message = f"Failed to export figure {entry['title']!r}: {exc}"
            logger.warning(message)
            warnings.append(message)
    for name, array in (
        ("Impact_total", env.total), ("Impact_manu", env.manufacturing),
        ("Impact_use", env.use), ("fault_cause", env.fault_cause), ("RU_age", env.ru_age),
    ):
        export_numpy(name, array, config.output.numpy_dir)
    logger.info("Done. Results in %s", config.output.lca_dir)
    return warnings
