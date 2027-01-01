"""DLT recording API based on BMW CarIT python-dlt.

BMW CarIT ``python-dlt`` (https://github.com/bmwcarit/python-dlt)
is a ctypes wrapper around libdlt: ``from dlt.dlt import DLTClient,
load``.  It is optional here because it needs the native libdlt
installed; when importable it is used to parse recorded ``.dlt``
files, otherwise the built-in AUTOSAR DLT parser below reads the
same storage format.

Install (optional, for the BMW library path)::

    sudo apt install libdlt2   # or build COVESA dlt-daemon
    pip install git+https://github.com/bmwcarit/python-dlt

Usage::

    recorder = self.dlt_recorder.start(
        "output/my.dlt", contexts=("DEM",), max_level="WARN"
    )
    ... provoke the ECU ...
    records = recorder.stop()          # filtered records
    recorder.query(contains="DTC")     # DLT filtering
    recorder.assert_contains("DTC")
"""

from __future__ import annotations

import json
import socket
import struct
import threading
import time
from pathlib import Path

from framework.logs import DltFilter, filter_dlt

_LEVELS = {1: "FATAL", 2: "ERROR", 3: "WARN", 4: "INFO",
           5: "DEBUG", 6: "VERBOSE"}


def bmw_python_dlt_available() -> bool:
    """True when BMW CarIT python-dlt + libdlt can be imported."""
    try:
        from dlt.dlt import load  # noqa: F401  (BMW CarIT python-dlt)
    except Exception:  # noqa: BLE001 - optional dependency
        return False
    return True


def parse_dlt_file(path) -> list[dict]:
    """Parse a .dlt storage file (BMW python-dlt if available)."""
    if bmw_python_dlt_available():
        try:
            from dlt.dlt import load

            records = []
            for msg in load(str(path)):
                records.append({
                    "context": str(getattr(msg, "ctid", "")).strip(),
                    "level": _LEVELS.get(
                        int(getattr(msg, "log_level", 4)), "INFO"
                    ),
                    "message": str(getattr(msg, "payload_decoded", msg)),
                    "timestamp_s": float(
                        getattr(msg, "timestamp", 0) or 0
                    ),
                })
            if records:
                return records
        except Exception:  # noqa: BLE001 - fall back to builtin
            pass
    return _parse_dlt_builtin(Path(path).read_bytes())


def _parse_dlt_builtin(data: bytes) -> list[dict]:
    """AUTOSAR DLT storage-format parser (verbose string payload)."""
    records = []
    offset = 0
    while offset + 16 <= len(data):
        if data[offset:offset + 3] != b"DLT":
            nxt = data.find(b"DLT", offset + 1)
            if nxt < 0:
                break
            offset = nxt
            continue
        # storage header: DLT\x01 + sec(4) + usec(4) + ecu id(4)
        offset += 16
        if offset + 4 > len(data):
            break
        htyp = data[offset]
        length = struct.unpack_from(">H", data, offset + 2)[0]
        frame = data[offset:offset + length]
        offset += length
        if len(frame) < 4:
            continue
        pos = 4
        if htyp & 0x04:  # WEID
            pos += 4
        if htyp & 0x08:  # WSID
            pos += 4
        timestamp = 0.0
        if htyp & 0x10:  # WTMS
            if pos + 4 <= len(frame):
                timestamp = struct.unpack_from(">I", frame, pos)[0] / 10000
            pos += 4
        context = ""
        level = "INFO"
        message = ""
        if htyp & 0x01 and pos + 10 <= len(frame):  # UEH extended hdr
            msin = frame[pos]
            level = _LEVELS.get((msin >> 4) & 0x07, "INFO")
            context = frame[pos + 6:pos + 10].decode(
                "ascii", "replace"
            ).strip("\x00 ")
            payload = frame[pos + 10:]
            # verbose string argument: type info(4) + len(2) + text
            if len(payload) >= 6:
                text_len = struct.unpack_from("<H", payload, 4)[0]
                message = payload[6:6 + text_len].decode(
                    "utf-8", "replace"
                ).rstrip("\x00")
            else:
                message = payload.decode("utf-8", "replace")
        records.append({
            "timestamp_s": timestamp, "context": context,
            "level": level, "message": message,
        })
    return records


class DltRecorder:
    """Record DLT from the ECU stream to a .dlt file, with filtering.

    The ECU streams binary AUTOSAR DLT frames (storage format) to
    subscribers asking for ``{"format": "dlt"}`` on TCP 3490.
    """

    def __init__(self, host: str, port: int = 3490):
        self.host = host
        self.port = port
        self.path: Path | None = None
        self.records: list[dict] = []
        self._filter = DltFilter()
        self._socket = None
        self._thread = None
        self._stop = threading.Event()
        self._file = None

    def start(self, path, dlt_filter: DltFilter | None = None,
              **filter_kwargs) -> "DltRecorder":
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._filter = dlt_filter or DltFilter(**filter_kwargs)
        self.records = []
        self._stop.clear()
        self._file = self.path.open("wb")
        self._socket = socket.create_connection(
            (self.host, self.port), timeout=5.0
        )
        request = {**self._filter.as_dict(), "format": "dlt"}
        self._socket.sendall(
            (json.dumps(request) + "\n").encode("utf-8")
        )
        self._thread = threading.Thread(
            target=self._receive_loop, daemon=True
        )
        self._thread.start()
        return self

    def _receive_loop(self) -> None:
        self._socket.settimeout(0.5)
        while not self._stop.is_set():
            try:
                chunk = self._socket.recv(8192)
            except socket.timeout:
                continue
            except OSError:
                return
            if not chunk:
                return
            if self._file:
                self._file.write(chunk)
                self._file.flush()

    def stop(self) -> list[dict]:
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
        if self._file is not None:
            self._file.close()
            self._file = None
        if self.path is not None and self.path.exists():
            self.records = filter_dlt(
                parse_dlt_file(self.path), self._filter
            )
        return self.records

    def query(self, dlt_filter=None, **filter_kwargs) -> list[dict]:
        return filter_dlt(self.records, dlt_filter, **filter_kwargs)

    def wait_for(self, contains: str, timeout_s: float = 5.0) -> dict:
        """Wait until a matching record is in the recording so far."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self._file:
                self._file.flush()
            if self.path and self.path.exists():
                records = filter_dlt(
                    _parse_dlt_builtin(self.path.read_bytes()),
                    self._filter,
                )
                matches = filter_dlt(records, contains=contains)
                if matches:
                    return matches[0]
            time.sleep(0.1)
        raise AssertionError(
            f"no DLT record containing {contains!r} in {self.path}"
        )

    def assert_contains(self, contains: str, **filter_kwargs) -> dict:
        matches = self.query(contains=contains, **filter_kwargs)
        if not matches:
            raise AssertionError(
                f"no DLT record containing {contains!r}; "
                f"records={self.records!r}"
            )
        return matches[0]
