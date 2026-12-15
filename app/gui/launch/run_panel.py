"""Launch panel: file selection, run mode buttons, and live console output.

Exposes ``RunPanel``, a ``QWidget`` that provides the full pre-run interface:
file path input, two run-mode buttons (with or without LCA), and a scrollable
console. Also exposes ``EmittingStream``, a ``QObject`` that redirects
``sys.stdout`` and ``sys.stderr`` to a Qt signal so pipeline output appears
in the console in real time.
"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import sqlite3
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QSettings, Qt, Signal
from PySide6.QtGui import QColor, QTextCursor
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.gui.launch.worker import RunnerThread
from app.gui.results.window import PlotWindow

logger = logging.getLogger(__name__)

_SETTINGS_ORG = "PELCA"
_SETTINGS_APP = "PELCA"
_KEY_LAST_FILE = "last_input_file"


class EmittingStream(QObject):
    """Qt-compatible stream that redirects ``write()`` calls to a Qt signal.

    Emits text as-is when it contains ``\\r`` (carriage-return progress bars),
    otherwise appends a trailing newline if absent.
    """

    text_written = Signal(str)

    def write(self, text: str) -> None:
        """Emit *text* via the signal."""
        if text:
            if "\r" not in text and not text.endswith("\n"):
                text += "\n"
            self.text_written.emit(text)

    def flush(self) -> None:
        pass

    def fileno(self) -> int:
        return 1


def _now() -> str:
    """UTC time, in the same format as the job queue."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class RunPanel(QWidget):
    """Widget combining file selection, run mode buttons, and a live console."""

    def __init__(self, parent=None, *, developer_mode: bool = False) -> None:
        super().__init__(parent)
        self._window = parent
        self.developer_mode = developer_mode
        # Runs launched from the buttons, by run number. Several can be active at
        # once: the buttons are never locked while a calculation is running.
        self._runs: dict[int, RunnerThread] = {}
        # What the job status window shows for these runs, in memory only.
        self.session_runs: list[dict] = []
        self._run_count = 0
        self.buttons = False
        self._settings = QSettings(_SETTINGS_ORG, _SETTINGS_APP)
        self._setup_ui()
        self._restore_last_file()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout()
        self._add_file_selection_section(layout)
        self._add_run_buttons(layout)
        self._add_console(layout)
        self._add_developer_controls(layout)
        self.setLayout(layout)

    def _add_file_selection_section(self, layout: QVBoxLayout) -> None:
        """Add file selection input and browse button to the layout."""
        file_selection_layout = QHBoxLayout()
        file_selection_layout.addWidget(QLabel("Select input file:"))

        self.file_path_edit = QLineEdit()
        file_selection_layout.addWidget(self.file_path_edit)

        browse_button = QPushButton("Browse")
        browse_button.clicked.connect(self.browse_file)
        file_selection_layout.addWidget(browse_button)

        layout.addLayout(file_selection_layout)

    def _add_run_buttons(self, layout: QVBoxLayout) -> None:
        """Add buttons to launch a LCIC-only or full LCA + LCIC run."""
        button_layout = QHBoxLayout()

        self.run_button = QPushButton("Run LCIC only")
        self.run_button.clicked.connect(self.run_lcic)

        self.run_button2 = QPushButton("Run LCA + LCIC")
        self.run_button2.clicked.connect(self.run_lca_lcic)
        button_layout.addWidget(self.run_button2)
        button_layout.addWidget(self.run_button)

        layout.addLayout(button_layout)

        self.run_button.hide()
        self.run_button2.hide()

    def _add_developer_controls(self, layout: QVBoxLayout) -> None:
        """Keep optional developer tools below the console."""
        footer = QHBoxLayout()
        footer.addStretch()
        self.jobs_button = QPushButton("Job status / queue")
        self.jobs_button.setFlat(True)
        self.jobs_button.setCursor(Qt.CursorShape.PointingHandCursor)
        font = self.jobs_button.font()
        font.setPointSizeF(max(8.0, font.pointSizeF() - 1.0))
        self.jobs_button.setFont(font)
        self.jobs_button.clicked.connect(self.show_jobs)
        self.jobs_button.setVisible(self.developer_mode)
        footer.addWidget(self.jobs_button)
        layout.addLayout(footer)

    def show_jobs(self) -> None:
        """Open the same persistent queue inspected by ``main_cli.py jobs status``."""
        if not self.developer_mode:
            return
        from app.gui.launch.jobs_dialog import JobsDialog

        if not hasattr(self, "jobs_dialog"):
            try:
                self.jobs_dialog = JobsDialog(self, input_path=self.file_path_edit.text,
                                              local_runs=lambda: self.session_runs)
            except (OSError, sqlite3.Error) as exc:
                QMessageBox.warning(self, "Queue unavailable", str(exc))
                return
        self.jobs_dialog.refresh()
        self.jobs_dialog.show()
        self.jobs_dialog.raise_()
        self.jobs_dialog.activateWindow()

    def run_lca_lcic(self) -> None:
        self.run_script(run_lca=True)

    def run_lcic(self) -> None:
        self.run_script(run_lca=False)

    def _add_console(self, layout: QVBoxLayout) -> None:
        """Add a console text area and redirect stdout/stderr into it."""
        self.text_edit_stdout = QTextEdit(self)
        self.text_edit_stdout.setReadOnly(True)
        layout.addWidget(self.text_edit_stdout)

        self.stdout_stream = EmittingStream()
        self.stdout_stream.text_written.connect(
            lambda text: self.append_output_stdout(text, is_error=False)
        )
        sys.stdout = self.stdout_stream

        self.stderr_stream = EmittingStream()
        self.stderr_stream.text_written.connect(
            lambda text: self.append_output_stdout(text, is_error=True)
        )
        sys.stderr = self.stderr_stream

    def append_output_stdout(self, text: str, is_error: bool = False) -> None:
        cursor = self.text_edit_stdout.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        fmt = cursor.charFormat()
        fmt.setForeground(QColor("grey") if is_error else QColor("white"))
        cursor.setCharFormat(fmt)
        # Split on \r: each segment after index 0 overwrites the current line
        # in-place, matching terminal carriage-return progress-bar behaviour.
        for i, segment in enumerate(text.split("\r")):
            if i > 0:
                cursor.movePosition(QTextCursor.MoveOperation.StartOfLine)
                cursor.movePosition(
                    QTextCursor.MoveOperation.EndOfLine,
                    QTextCursor.MoveMode.KeepAnchor,
                )
                cursor.removeSelectedText()
            if segment:
                cursor.insertText(segment)
        self.text_edit_stdout.setTextCursor(cursor)
        self.text_edit_stdout.ensureCursorVisible()

    def browse_file(self) -> None:
        """Open a file dialog to select an input file.

        The dialog opens in the directory of the last used file, if it still exists.
        """
        last = str(self._settings.value(_KEY_LAST_FILE, ""))
        start_dir = str(Path(last).parent) if last and Path(last).exists() else ""
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Input File",
            start_dir,
            "Excel files (*.xlsx *.xlsm);;All files (*)",
        )
        if file_path:
            self.file_path_edit.setText(file_path)
            self._save_last_file(file_path)
            if not self.buttons:
                self.run_button.show()
                self.run_button2.show()
                self.buttons = True

    @property
    def is_running(self) -> bool:
        """True while at least one run started from this panel is active."""
        return bool(self._runs)

    def run_script(self, run_lca: bool) -> None:
        """Start the pipeline in a background thread.

        Each click starts a new, independent run, even if others are still
        running. Simultaneous LCA calculations wait for each other on the
        shared Brightway2 lock (see ``app.core.resources``).
        """
        file_path = self.file_path_edit.text()
        if not file_path:
            QMessageBox.warning(self, "No file selected", "Please select an input file first.")
            return
        if not Path(file_path).is_file():
            QMessageBox.warning(self, "Invalid input file",
                                f"This is not an existing Excel file:\n{file_path}")
            return

        self._save_last_file(file_path)
        self._run_count += 1
        run_id = self._run_count
        mode = "LCA + LCIC" if run_lca else "LCIC only"
        logger.info("[Run %d] %s started: %s", run_id, mode, file_path)

        started = _now()
        self.session_runs.append({
            "id": run_id, "mode": mode, "input_path": file_path, "status": "running",
            "stage": "starting", "created_at": started, "updated_at": started,
            "output_path": None, "error": None,
        })
        worker = RunnerThread(file_path, run_lca=run_lca)
        worker.stage.connect(lambda stage, rid=run_id: self._update_run(rid, stage=stage))
        worker.finished.connect(lambda result, rid=run_id: self.on_finished(result, rid))
        worker.error.connect(lambda message, rid=run_id: self.on_error(message, rid))
        worker.progress.connect(lambda msg, rid=run_id: logger.info("[Run %d] %s", rid, msg))
        self._runs[run_id] = worker
        self.worker = worker  # most recent run
        worker.start()

    def _update_run(self, run_id: int | None, **changes) -> None:
        """Record a run's progress for the job status window."""
        for record in self.session_runs:
            if record["id"] == run_id:
                record.update(changes, updated_at=_now())

    def _forget_run(self, run_id: int | None) -> None:
        """Release a finished run's thread once it has fully stopped."""
        worker = self._runs.pop(run_id, None)
        if worker is not None:
            # The result signal is emitted at the very end of run(): wait for the
            # thread to return so Qt never destroys a running QThread.
            worker.wait()

    def handle_figures(self, result: dict) -> None:
        """Display the plot window with results from the pipeline."""
        self.plot_window = PlotWindow(self._window, result)
        self.plot_window.show()

    def on_finished(self, result: dict, run_id: int | None = None) -> None:
        """Handle successful pipeline completion."""
        self._forget_run(run_id)
        try:
            output = str(result["config"].output.lca_dir.resolve())
        except (AttributeError, KeyError, TypeError, OSError):
            output = None
        self._update_run(run_id, status="succeeded", stage="done", output_path=output)
        prefix = f"[Run {run_id}] " if run_id is not None else ""
        logger.info("%sPipeline completed successfully.", prefix)
        self.handle_figures(result)

    def on_error(self, error_message: str, run_id: int | None = None) -> None:
        """Handle pipeline errors without affecting the other runs."""
        self._forget_run(run_id)
        self._update_run(run_id, status="failed", error=error_message)
        prefix = f"[Run {run_id}] " if run_id is not None else ""
        logger.error("%sPipeline error: %s", prefix, error_message)
        QMessageBox.critical(self, "Error", prefix + error_message)

    # ── persistence ──────────────────────────────────────────────────────────

    def _save_last_file(self, file_path: str) -> None:
        """Persist *file_path* in application settings."""
        self._settings.setValue(_KEY_LAST_FILE, file_path)

    def _restore_last_file(self) -> None:
        """Populate the file field with the last used path if it still exists."""
        last = str(self._settings.value(_KEY_LAST_FILE, ""))
        if last and Path(last).exists():
            self.file_path_edit.setText(last)
            self.run_button.show()
            self.run_button2.show()
            self.buttons = True
