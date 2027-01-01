"""DLT-style logging manager.

Inspired by AUTOSAR Diagnostic Log and Trace (DLT): every log record
carries a timestamp, a context ID (the component, e.g. ``EMGR``), a log
level and a message. Records are kept in a bounded ring buffer so testers
can query recent logs over diagnostics (DID 0xF102) without shell access
to the ECU.
"""

from __future__ import annotations

import json
import re
import struct
import socket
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


def encode_dlt_storage_frame(record: dict, ecu_id: bytes = b"VECU") -> bytes:
    """AUTOSAR DLT storage-format frame (verbose string payload).

    Parseable by BMW CarIT python-dlt ``dlt.dlt.load`` and by the
    framework's built-in parser.
    """
    level = LogLevel[record["level"]].value
    context = record["context"].encode("ascii", "replace")[:4]
    context = context.ljust(4, b"\x00")
    text = record["message"].encode("utf-8") + b"\x00"
    # verbose string argument: type info (STRG) + length + text
    payload = struct.pack("<I", 0x00000200) + struct.pack(
        "<H", len(text)
    ) + text
    msin = 0x01 | (level << 4)  # verbose, log message
    extended = bytes([msin, 1]) + b"VECU" + context
    timestamp = int(record["timestamp_s"] * 10000)
    # HTYP: UEH | WEID | WTMS, version 1
    htyp = 0x01 | 0x04 | 0x10 | (1 << 5)
    length = 4 + 4 + 4 + len(extended) + len(payload)
    standard = bytes([htyp, record.get("seq", 0) & 0xFF]) + struct.pack(
        ">H", length
    ) + ecu_id.ljust(4, b"\x00")[:4] + struct.pack(">I", timestamp)
    now = time.time()
    storage = (
        b"DLT\x01"
        + struct.pack("<I", int(now))
        + struct.pack("<I", int((now % 1) * 1_000_000))
        + ecu_id.ljust(4, b"\x00")[:4]
    )
    return storage + standard + extended + payload


class DltManager:
    """Thread-safe ring-buffer log store with per-context filtering."""

    def __init__(
        self,
        capacity: int = 1000,
        echo: bool = True,
        bind_host: str = "0.0.0.0",
        stream_port: int = 3490,
    ) -> None:
        self._records: deque[dict] = deque(maxlen=capacity)
        self._lock = threading.Lock()
        self._echo = echo
        self._min_level = LogLevel.VERBOSE
        self._started = time.monotonic()
        self._seq = 0
        self._bind_host = bind_host
        self.stream_port = stream_port
        self._subscribers: list[tuple[socket.socket, dict]] = []
        self._server: socket.socket | None = None
        self._stop_event = threading.Event()

    # -- lifecycle (managed by the Execution Manager) -------------------
    def start(self) -> None:
        self._stop_event.clear()
        self._start_stream_server()
        self.log("DLT", LogLevel.INFO, "DLT manager started")

    def stop(self) -> None:
        self.log("DLT", LogLevel.INFO, "DLT manager stopped")
        self._stop_event.set()
        if self._server is not None:
            try:
                self._server.close()
            except OSError:
                pass
            self._server = None
        with self._lock:
            subscribers = list(self._subscribers)
            self._subscribers.clear()
        for conn, _flt in subscribers:
            try:
                conn.close()
            except OSError:
                pass

    # -- live streaming capture (TCP 3490, JSON lines) ------------------
    def _start_stream_server(self) -> None:
        if not self.stream_port:
            return
        try:
            server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server.bind((self._bind_host, self.stream_port))
            server.listen(8)
            server.settimeout(0.5)
        except OSError as exc:
            print(f"DLT stream server unavailable: {exc}", flush=True)
            return
        self._server = server
        threading.Thread(
            target=self._accept_loop, name="dlt-stream", daemon=True
        ).start()

    def _accept_loop(self) -> None:
        while not self._stop_event.is_set() and self._server:
            try:
                conn, _addr = self._server.accept()
            except (socket.timeout, OSError):
                continue
            threading.Thread(
                target=self._serve_subscriber, args=(conn,),
                daemon=True,
            ).start()

    @staticmethod
    def _matches(record: dict, flt: dict) -> bool:
        contexts = flt.get("contexts") or (
            [flt["context"]] if flt.get("context") else None
        )
        if contexts and record["context"] not in contexts:
            return False
        levels = flt.get("levels") or (
            [flt["level"]] if flt.get("level") else None
        )
        if levels and record["level"] not in levels:
            return False
        max_level = flt.get("max_level")
        if max_level and LogLevel[record["level"]] > LogLevel[
            str(max_level).upper()
        ]:
            return False
        if flt.get("contains") and (
            flt["contains"] not in record["message"]
        ):
            return False
        if flt.get("regex") and not re.search(
            flt["regex"], record["message"]
        ):
            return False
        return True

    @staticmethod
    def _send_record(conn, flt: dict, record: dict) -> None:
        if flt.get("format") == "dlt":
            conn.sendall(encode_dlt_storage_frame(record))
        else:
            conn.sendall(
                (json.dumps(record) + "\n").encode("utf-8")
            )

    def _serve_subscriber(self, conn: socket.socket) -> None:
        """First line: JSON filter; then matching records stream live."""
        try:
            conn.settimeout(5.0)
            data = b""
            while b"\n" not in data and len(data) < 8192:
                chunk = conn.recv(4096)
                if not chunk:
                    conn.close()
                    return
                data += chunk
            try:
                flt = json.loads(data.splitlines()[0] or b"{}")
            except (ValueError, IndexError):
                flt = {}
            conn.settimeout(None)
            with self._lock:
                self._subscribers.append((conn, flt))
                backlog = [
                    r for r in self._records if self._matches(r, flt)
                ] if flt.get("backlog") else []
            for record in backlog:
                self._send_record(conn, flt, record)
            # Keep the connection open until the client goes away.
            while conn.recv(4096):
                pass
        except OSError:
            pass
        finally:
            with self._lock:
                self._subscribers = [
                    (c, f) for c, f in self._subscribers if c is not conn
                ]
            try:
                conn.close()
            except OSError:
                pass

    # -- logging ---------------------------------------------------------
    def log(self, context: str, level: LogLevel, message: str) -> dict:
        with self._lock:
            self._seq += 1
            record = {
                "seq": self._seq,
                "timestamp_s": round(
                    time.monotonic() - self._started, 3
                ),
                "context": context,
                "level": level.name,
                "message": message,
            }
            self._records.append(record)
            subscribers = list(self._subscribers)
        for conn, flt in subscribers:
            if self._matches(record, flt):
                try:
                    self._send_record(conn, flt, record)
                except OSError:
                    pass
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
