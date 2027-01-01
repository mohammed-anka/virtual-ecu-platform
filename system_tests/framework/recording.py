"""Whole-execution DLT + tcpdump recording into the output folder.

Started by conftest for every run (when an ECU is reachable):

- ``output/dlt.jsonl`` + ``output/dlt.log`` + ``output/recording.dlt``
  DLT for the whole execution (live stream, reconnecting).
- ``output/packets.jsonl`` + ``output/packets.pcap``
  tcpdump/packet recording for the whole execution.
- Per test case, the slice recorded during that test is written to
  ``output/test_cases_data/<node-id>/`` as ``dlt.jsonl``/``dlt.log``
  and ``packets.jsonl``/``packets.pcap``.
"""

from __future__ import annotations

import json
import socket
import threading
import time
from pathlib import Path

from framework.packet_capture import SNIFFER, PacketCapture


class ExecutionRecorder:
    def __init__(self, host: str, dlt_port: int, output_dir):
        self.host = host
        self.dlt_port = dlt_port
        self.output_dir = Path(output_dir)
        self.dlt_records: list[dict] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._packet_marker = SNIFFER.marker()

    def start(self) -> "ExecutionRecorder":
        self._packet_marker = SNIFFER.marker()
        self._thread = threading.Thread(
            target=self._dlt_loop, name="dlt-execution-recorder",
            daemon=True,
        )
        self._thread.start()
        return self

    def _dlt_loop(self) -> None:
        """Live DLT stream with reconnect (ECU may boot/sleep)."""
        while not self._stop.is_set():
            try:
                sock = socket.create_connection(
                    (self.host, self.dlt_port), timeout=2.0
                )
            except OSError:
                self._stop.wait(0.5)
                continue
            try:
                sock.sendall(b'{"backlog": true}\n')
                sock.settimeout(0.5)
                buffer = b""
                while not self._stop.is_set():
                    try:
                        chunk = sock.recv(8192)
                    except socket.timeout:
                        continue
                    if not chunk:
                        break
                    buffer += chunk
                    while b"\n" in buffer:
                        line, buffer = buffer.split(b"\n", 1)
                        if not line.strip():
                            continue
                        try:
                            record = json.loads(line)
                        except ValueError:
                            continue
                        with self._lock:
                            # backlog repeats after reconnect: dedupe
                            if not self.dlt_records or (
                                record.get("seq", 0)
                                > self.dlt_records[-1].get("seq", 0)
                            ):
                                self.dlt_records.append(record)
            except OSError:
                pass
            finally:
                try:
                    sock.close()
                except OSError:
                    pass
            self._stop.wait(0.3)

    def dlt_marker(self) -> int:
        with self._lock:
            return len(self.dlt_records)

    def dlt_since(self, marker: int) -> list[dict]:
        with self._lock:
            return list(self.dlt_records[marker:])

    @staticmethod
    def write_dlt(records, directory) -> None:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        with (directory / "dlt.jsonl").open("w", encoding="utf-8") as fh:
            for record in records:
                fh.write(json.dumps(record) + "\n")
        with (directory / "dlt.log").open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(
                    f"[{r.get('timestamp_s', 0):9.3f}] "
                    f"{r.get('context', ''):6s} "
                    f"{r.get('level', ''):7s} {r.get('message', '')}\n"
                )

    def write_test_slice(self, directory, dlt_marker: int,
                         packet_marker: int) -> None:
        """Per-test-case DLT + tcpdump pcap in the test case folder."""
        directory = Path(directory)
        self.write_dlt(self.dlt_since(dlt_marker), directory)
        capture = PacketCapture()
        capture._marker = packet_marker
        capture.export_jsonl(directory / "packets.jsonl")
        capture.export_pcap(directory / "packets.pcap")

    def finish(self) -> None:
        """Stop and write whole-execution DLT + tcpdump to output/."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        with self._lock:
            records = list(self.dlt_records)
        self.write_dlt(records, self.output_dir)
        capture = PacketCapture()
        capture._marker = self._packet_marker
        capture.export_jsonl(self.output_dir / "packets.jsonl")
        capture.export_pcap(self.output_dir / "packets.pcap")
