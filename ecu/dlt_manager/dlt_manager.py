"""DLT-style logging manager.

Inspired by AUTOSAR Diagnostic Log and Trace (DLT): every log record
carries a timestamp, a context ID (the component, e.g. ``EMGR``), a log
level and a message. Records are kept in a bounded ring buffer so testers
can query recent logs over diagnostics (DID 0xF102) without shell access
to the ECU.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from enum import IntEnum


class LogLevel(IntEnum):
    FATAL = 1
    ERROR = 2
    WARN = 3
    INFO = 4
    DEBUG = 5
    VERBOSE = 6


class DltManager:
    """Thread-safe ring-buffer log store with per-context filtering."""

    def __init__(self, capacity: int = 1000, echo: bool = True) -> None:
        self._records: deque[dict] = deque(maxlen=capacity)
        self._lock = threading.Lock()
        self._echo = echo
        self._min_level = LogLevel.VERBOSE
        self._started = time.monotonic()

    # -- lifecycle (managed by the Execution Manager) -------------------
    def start(self) -> None:
        self.log("DLT", LogLevel.INFO, "DLT manager started")

    def stop(self) -> None:
        self.log("DLT", LogLevel.INFO, "DLT manager stopped")

    # -- logging ---------------------------------------------------------
    def log(self, context: str, level: LogLevel, message: str) -> dict:
        record = {
            "timestamp_s": round(time.monotonic() - self._started, 3),
            "context": context,
            "level": level.name,
            "message": message,
        }
        with self._lock:
            self._records.append(record)
        if self._echo and level <= self._min_level:
            print(
                f"[{record['timestamp_s']:9.3f}] {context:6s} "
                f"{level.name:7s} {message}",
                flush=True,
            )
        return record

    def fatal(self, context: str, message: str) -> None:
        self.log(context, LogLevel.FATAL, message)

    def error(self, context: str, message: str) -> None:
        self.log(context, LogLevel.ERROR, message)

    def warn(self, context: str, message: str) -> None:
        self.log(context, LogLevel.WARN, message)

    def info(self, context: str, message: str) -> None:
        self.log(context, LogLevel.INFO, message)

    def debug(self, context: str, message: str) -> None:
        self.log(context, LogLevel.DEBUG, message)

    # -- query ------------------------------------------------------------
    def query(
        self,
        context: str | None = None,
        max_level: LogLevel | None = None,
        limit: int = 50,
    ) -> list[dict]:
        with self._lock:
            records = list(self._records)
        if context:
            records = [r for r in records if r["context"] == context]
        if max_level is not None:
            records = [
                r for r in records if LogLevel[r["level"]] <= max_level
            ]
        return records[-limit:]
