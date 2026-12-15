"""Bounded, process-owned log streams which survive dispatcher restarts."""

from pathlib import Path
import threading


class RotatingStream:
    encoding = "utf-8"

    def __init__(self, path: Path, *, max_bytes=10 * 1024 * 1024, backups=2):
        if max_bytes < 1 or backups < 0:
            raise ValueError("Invalid log size or backup count")
        self.path, self.max_bytes, self.backups = path, max_bytes, backups
        self.lock = threading.RLock()
        self.handle = path.open("ab")

    def _rotate(self):
        self.handle.close()
        for number in range(self.backups, 0, -1):
            source = self.path if number == 1 else self.path.with_name(f"{self.path.name}.{number - 1}")
            target = self.path.with_name(f"{self.path.name}.{number}")
            if source.exists():
                source.replace(target)
        self.handle = self.path.open("wb")

    def write(self, text):
        encoded = text.encode("utf-8", errors="replace")
        # A single huge print should not defeat the storage bound.
        if len(encoded) > self.max_bytes:
            encoded = encoded[-self.max_bytes:]
        with self.lock:
            if self.handle.tell() + len(encoded) > self.max_bytes:
                self._rotate()
            self.handle.write(encoded)
            self.handle.flush()
        return len(text)

    def flush(self):
        with self.lock:
            self.handle.flush()

    def isatty(self):
        return False

    def fileno(self):
        return self.handle.fileno()

    def close(self):
        with self.lock:
            self.handle.close()
