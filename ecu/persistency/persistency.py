"""Persistency: simple key-value storage surviving ECU restarts.

Values are stored as JSON on disk (a Docker volume in the image, a plain
file locally). Writes are atomic via write-to-temp + rename.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path


class Persistency:
    def __init__(self, path: str, dlt=None) -> None:
        self._path = Path(path)
        self._dlt = dlt
        self._lock = threading.Lock()
        self._data: dict = {}

    def start(self) -> None:
        with self._lock:
            if self._path.exists():
                try:
                    self._data = json.loads(
                        self._path.read_text(encoding="utf-8")
                    )
                except (OSError, json.JSONDecodeError) as exc:
                    self._data = {}
                    if self._dlt:
                        self._dlt.warn(
                            "PERS", f"persistency file unreadable: {exc}"
                        )
            if self._dlt:
                self._dlt.info(
                    "PERS", f"persistency ready at {self._path}"
                )

    def stop(self) -> None:
        self._flush()

    def get(self, key: str, default=None):
        with self._lock:
            return self._data.get(key, default)

    def set(self, key: str, value) -> None:
        with self._lock:
            self._data[key] = value
        self._flush()

    def _flush(self) -> None:
        with self._lock:
            snapshot = dict(self._data)
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
            os.replace(tmp, self._path)
        except OSError as exc:
            if self._dlt:
                self._dlt.error("PERS", f"persistency flush failed: {exc}")
