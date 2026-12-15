"""Live view of this GUI session's calculations, plus queue submission.

It lists the runs started with the Run buttons (``Run 1``, ``Run 2``…) and the
requests submitted to the job queue from this window.

The queue itself is shared with the CLI and persists on disk, but the window
only lists requests submitted since the application was opened: nothing from
previous sessions is shown.
"""

import getpass
from pathlib import Path
import sqlite3

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QTextEdit, QVBoxLayout,
)

from app.jobs.store import JobStore
from app.jobs.health import read_health

# Requests submitted during this application session, per queue file. Kept in
# memory only, so the list starts empty every time the application opens.
_SESSION_JOBS: dict[Path, list[int]] = {}


def session_jobs(store) -> list[int]:
    return _SESSION_JOBS.setdefault(Path(store.path).resolve(), [])


class JobsDialog(QDialog):
    def __init__(self, parent=None, *, input_path=None, store=None, local_runs=None):
        super().__init__(parent)
        self.store = store or JobStore(timeout=0.2)
        self.input_path = input_path
        # Runs started with the Run buttons of the main window (list of dicts).
        self.local_runs = local_runs or (lambda: [])
        self.user = getpass.getuser()
        self.setWindowTitle("PELCA — Job status")
        self.resize(1000, 620)
        layout = QVBoxLayout(self)
        self.queue_label = QLabel()
        self.queue_label.setWordWrap(True)
        layout.addWidget(self.queue_label)
        self.worker_label = QLabel()
        layout.addWidget(self.worker_label)
        controls = QHBoxLayout()
        for text, callback in (
            ("Refresh", self.refresh), ("Choose queue…", self.choose_queue),
            ("Submit LCA + LCIC", lambda: self.submit(True)),
            ("Submit LCIC only", lambda: self.submit(False)),
        ):
            button = QPushButton(text)
            button.clicked.connect(callback)
            controls.addWidget(button)
        layout.addLayout(controls)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["ID", "Status", "Stage", "User", "Input", "Submitted (UTC)", "Updated (UTC)"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self.show_details)
        layout.addWidget(self.table, 2)
        self.page_label = QLabel()
        layout.addWidget(self.page_label)
        self.details = QTextEdit()
        self.details.setReadOnly(True)
        layout.addWidget(self.details, 1)
        actions = QHBoxLayout()
        for text, callback in (("Cancel request", self.cancel), ("Retry stage", self.retry), ("Close", self.close)):
            button = QPushButton(text)
            button.clicked.connect(callback)
            actions.addWidget(button)
        layout.addLayout(actions)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.refresh)
        self.refresh()
        self.timer.start()

    def selected_key(self):
        """("run", n) for a Run-button calculation, ("job", id) for a queue request."""
        row = self.table.currentRow()
        item = self.table.item(row, 0) if row >= 0 else None
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def selected_id(self):
        key = self.selected_key()
        return key[1] if key and key[0] == "job" else None

    def _local_run(self, run_id):
        return next((run for run in self.local_runs() if run["id"] == run_id), None)

    def refresh(self):
        selected = self.selected_key()
        try:
            runs = list(reversed(self.local_runs()))  # newest first
            jobs = []
            for job_id in reversed(session_jobs(self.store)):  # newest first
                try:
                    jobs.append(self.store.get(job_id))
                except ValueError:
                    continue  # removed by maintenance meanwhile
            self.page_label.setText(f"This session: {len(runs)} run(s) started with the Run buttons, "
                                    f"{len(jobs)} request(s) submitted to the queue")
            self.queue_label.setText(f"Queue: {self.store.path}")
            health = read_health(self.store.path)
            worker = ("Worker stopped — requests will wait until it is started."
                      if health["status"] == "stopped" else f"Worker {health['status']}")
            if health.get("error"):
                worker += f" — {health['error']}"
            self.worker_label.setText(worker)
            self.table.blockSignals(True)
            try:
                rows = [(("run", run["id"]), (f"Run {run['id']}", run["status"],
                          f"{run['stage']} ({run['mode']})", self.user, run["input_path"],
                          run["created_at"], run["updated_at"])) for run in runs]
                for job in jobs:
                    status = job["status"]
                    if status == "running" and job["cancel_requested"]:
                        status += " (cancelling)"
                    rows.append((("job", job["id"]), (job["id"], status, job["stage"], job["owner"],
                                 job["input_path"], job["created_at"], job["updated_at"])))
                self.table.setRowCount(len(rows))
                for row, (key, values) in enumerate(rows):
                    for column, value in enumerate(values):
                        item = QTableWidgetItem(str(value))
                        item.setData(Qt.ItemDataRole.UserRole, key)
                        self.table.setItem(row, column, item)
                    if key == selected:
                        self.table.selectRow(row)
                self.table.resizeColumnsToContents()
                self.table.setColumnWidth(4, 260)
            finally:
                self.table.blockSignals(False)
            self.show_details()
        except (OSError, sqlite3.Error, ValueError) as exc:
            self.worker_label.setText(f"Cannot read queue: {exc}")

    def show_details(self):
        key = self.selected_key()
        if key is None:
            self.details.setPlainText("Select a calculation to see its progress and results.")
            return
        if key[0] == "run":
            run = self._local_run(key[1])
            if run is None:
                self.details.setPlainText("")
                return
            lines = [f"Run {run['id']} ({run['mode']}): {run['status']} / {run['stage']}",
                     f"Input: {run['input_path']}",
                     f"Results: {run['output_path'] or 'not available yet'}",
                     f"Started (UTC): {run['created_at']}",
                     "Started with the Run buttons: progress is shown in the main console."]
            if run["error"]:
                lines.append(f"Error: {run['error']}")
            self.details.setPlainText("\n".join(lines))
            return
        job_id = key[1]
        try:
            job = self.store.get(job_id)
            lines = [f"Job {job_id}: {job['status']} / {job['stage']}",
                     f"Results: {job['output_path'] or 'not available yet'}",
                     f"Log: {self.store.directory(job_id) / 'worker.log'}",
                     f"Startup/native log: {self.store.directory(job_id) / 'bootstrap.log'}"]
            for field in ("warnings", "error"):
                if job[field]:
                    lines.append(f"{field.title()}: {job[field]}")
            lines.extend(f"{e['created_at']}  {e['stage']} → {e['status']}  {e['message'] or ''}"
                         for e in self.store.history(job_id))
            scroll = self.details.verticalScrollBar().value()
            self.details.setPlainText("\n".join(lines))
            self.details.verticalScrollBar().setValue(scroll)
        except (OSError, sqlite3.Error, ValueError) as exc:
            self.details.setPlainText(str(exc))

    def choose_queue(self):
        filename, _ = QFileDialog.getOpenFileName(self, "Choose shared queue", str(self.store.path.parent),
                                                "SQLite databases (*.sqlite3 *.db);;All files (*)")
        if filename:
            try:
                self.store = JobStore(Path(filename), timeout=0.2)
                self.table.clearSelection()
                self.table.setCurrentCell(-1, -1)
                self.refresh()
            except (OSError, sqlite3.Error) as exc:
                QMessageBox.warning(self, "Queue unavailable", str(exc))

    def submit(self, run_lca):
        filename = self.input_path() if self.input_path else ""
        if not filename:
            filename, _ = QFileDialog.getOpenFileName(self, "Select input", "", "Excel files (*.xlsx *.xlsm)")
        if filename:
            try:
                job = self.store.submit(Path(filename), run_lca=run_lca, owner=getpass.getuser())
                session_jobs(self.store).append(job["id"])
                self.refresh()
                for row in range(self.table.rowCount()):
                    if self.table.item(row, 0).data(Qt.ItemDataRole.UserRole) == ("job", job["id"]):
                        self.table.selectRow(row)
            except (OSError, sqlite3.Error, ValueError) as exc:
                QMessageBox.warning(self, "Cannot submit request", str(exc))

    def cancel(self):
        self._action(self.store.cancel)

    def retry(self):
        self._action(self.store.retry)

    def _action(self, action):
        key = self.selected_key()
        if key and key[0] == "run":
            QMessageBox.information(self, "Run started from the main window",
                                    "Calculations started with the Run buttons cannot be "
                                    "cancelled or retried here; only queue requests can.")
            return
        job_id = self.selected_id()
        if job_id is not None:
            try:
                action(job_id)
                self.refresh()
            except (OSError, sqlite3.Error, ValueError) as exc:
                QMessageBox.warning(self, "Cannot update request", str(exc))

    def showEvent(self, event):
        self.timer.start()
        super().showEvent(event)

    def closeEvent(self, event):
        self.timer.stop()
        super().closeEvent(event)
