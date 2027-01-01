"""DLT log capture/query, the role ITF's DLT plugin provides.

Our ECU exposes DLT-style records over diagnostics (DID 0xF102,
latest 50) instead of a DLT daemon wire protocol, so capture is a
snapshot/diff over that DID: take a baseline before the test, then
ask what appeared during it, filtered by context/level/text.
"""

from __future__ import annotations


def _key(record: dict) -> tuple:
    return (
        record.get("timestamp_s"),
        record.get("context"),
        record.get("level"),
        record.get("message"),
    )


def filter_logs(
    records,
    *,
    context: str | None = None,
    level: str | None = None,
    contains: str | None = None,
) -> list:
    out = []
    for record in records:
        if context and record.get("context") != context:
            continue
        if level and record.get("level") != level:
            continue
        if contains and contains not in str(record.get("message", "")):
            continue
        out.append(record)
    return out


class DltLogCapture:
    """Baseline + diff capture over a target's ``dlt_logs()`` role."""

    def __init__(self, target):
        self._target = target
        self.baseline: list = []
        self.captured: list = []

    def start(self) -> "DltLogCapture":
        self.baseline = self._target.dlt_logs()
        return self

    def stop(self) -> list:
        seen = {_key(r) for r in self.baseline}
        self.captured = [
            r for r in self._target.dlt_logs() if _key(r) not in seen
        ]
        return self.captured

    def query(self, **filters) -> list:
        """Captured records (after stop) matching the filters."""
        return filter_logs(self.captured, **filters)

    def assert_contains(self, contains: str, **filters) -> dict:
        matches = self.query(contains=contains, **filters)
        if not matches:
            raise AssertionError(
                f"no DLT record containing {contains!r} captured; "
                f"captured={self.captured!r}"
            )
        return matches[0]


# -- live DLT streaming capture + filtering ------------------------------
import json as _json
import re as _re
import socket as _socket
import threading as _threading
import time as _time
from dataclasses import dataclass as _dataclass
from pathlib import Path as _Path

_LEVEL_ORDER = {
    "FATAL": 1, "ERROR": 2, "WARN": 3,
    "INFO": 4, "DEBUG": 5, "VERBOSE": 6,
}


@_dataclass
class DltFilter:
    """DLT filtering: context(s), level(s)/max_level, text, regex."""

    context: str | None = None
    contexts: tuple | None = None
    level: str | None = None
    levels: tuple | None = None
    max_level: str | None = None
    contains: str | None = None
    regex: str | None = None

    def matches(self, record: dict) -> bool:
        contexts = self.contexts or (
            (self.context,) if self.context else None
        )
        if contexts and record.get("context") not in contexts:
            return False
        levels = self.levels or ((self.level,) if self.level else None)
        if levels and record.get("level") not in levels:
            return False
        if self.max_level and _LEVEL_ORDER.get(
            record.get("level", ""), 99
        ) > _LEVEL_ORDER[self.max_level.upper()]:
            return False
        if self.contains and self.contains not in str(
            record.get("message", "")
        ):
            return False
        if self.regex and not _re.search(
            self.regex, str(record.get("message", ""))
        ):
            return False
        return True

    def as_dict(self) -> dict:
        return {
            k: (list(v) if isinstance(v, tuple) else v)
            for k, v in self.__dict__.items() if v is not None
        }


def filter_dlt(records, dlt_filter: DltFilter | None = None,
               **filter_kwargs) -> list:
    active = dlt_filter or DltFilter(**filter_kwargs)
    return [r for r in records if active.matches(r)]


class DltStreamCapture:
    """Live DLT capture over TCP 3490 with server+client filtering.

    Usage:
        capture = self.dlt_stream.start(context="DEM", max_level="WARN")
        ... provoke the ECU ...
        records = capture.stop()
        capture.assert_contains("DTC")
        capture.export_jsonl("dlt.jsonl")
    """

    def __init__(self, host: str, port: int = 3490):
        self.host = host
        self.port = port
        self.captured: list = []
        self._socket = None
        self._thread = None
        self._stop = _threading.Event()
        self._filter = DltFilter()

    def start(self, dlt_filter: DltFilter | None = None,
              backlog: bool = False, **filter_kwargs) -> "DltStreamCapture":
        self._filter = dlt_filter or DltFilter(**filter_kwargs)
        self.captured = []
        self._stop.clear()
        self._socket = _socket.create_connection(
            (self.host, self.port), timeout=5.0
        )
        request = {**self._filter.as_dict(), "backlog": backlog}
        self._socket.sendall(
            (_json.dumps(request) + "\n").encode("utf-8")
        )
        self._thread = _threading.Thread(
            target=self._receive_loop, daemon=True
        )
        self._thread.start()
        return self

    def _receive_loop(self) -> None:
        buffer = b""
        self._socket.settimeout(0.5)
        while not self._stop.is_set():
            try:
                chunk = self._socket.recv(8192)
            except _socket.timeout:
                continue
            except OSError:
                return
            if not chunk:
                return
            buffer += chunk
            while b"\n" in buffer:
                line, buffer = buffer.split(b"\n", 1)
                if not line.strip():
                    continue
                try:
                    record = _json.loads(line)
                except ValueError:
                    continue
                if self._filter.matches(record):
                    self.captured.append(record)

    def stop(self) -> list:
        self._stop.set()
        if self._socket is not None:
            try:
                self._socket.close()
            except OSError:
                pass
            self._socket = None
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None
        return self.captured

    def query(self, dlt_filter=None, **filter_kwargs) -> list:
        return filter_dlt(self.captured, dlt_filter, **filter_kwargs)

    def wait_for(self, contains: str, timeout_s: float = 5.0,
                 **filter_kwargs) -> dict:
        deadline = _time.monotonic() + timeout_s
        while _time.monotonic() < deadline:
            matches = self.query(contains=contains, **filter_kwargs)
            if matches:
                return matches[0]
            _time.sleep(0.05)
        raise AssertionError(
            f"no DLT record containing {contains!r} within "
            f"{timeout_s}s; captured={self.captured!r}"
        )

    def assert_contains(self, contains: str, **filter_kwargs) -> dict:
        matches = self.query(contains=contains, **filter_kwargs)
        if not matches:
            raise AssertionError(
                f"no DLT record containing {contains!r}; "
                f"captured={self.captured!r}"
            )
        return matches[0]

    def export_jsonl(self, path) -> _Path:
        path = _Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as fh:
            for record in self.captured:
                fh.write(_json.dumps(record) + "\n")
        return path

    def export_text(self, path) -> _Path:
        path = _Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as fh:
            for r in self.captured:
                fh.write(
                    f"[{r.get('timestamp_s', 0):9.3f}] "
                    f"{r.get('context', ''):6s} "
                    f"{r.get('level', ''):7s} {r.get('message', '')}\n"
                )
        return path
