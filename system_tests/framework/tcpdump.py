"""Tcpdump recording tool: start, stop, filter.

Uses the real ``tcpdump`` binary when it is installed and the
process may capture (root / CAP_NET_RAW); otherwise falls back to
the framework's instrumented packet sniffer, which records the
same framework traffic and exports a Wireshark-openable pcap.
Either way the API and the resulting ``.pcap`` are the same, and
``mode`` tells the test which path was used.

    recorder = self.tcpdump.start("output/capture.pcap",
                                  bpf="host 172.28.0.10")
    ... restart ECU, ping it ...
    packets = recorder.stop()
    announcements = recorder.filter(protocol="doip",
                                    contains_hex="0004")
    recorder.export_filtered("filtered.pcap", protocol="doip")
"""

from __future__ import annotations

import shutil
import socket
import struct
import subprocess
import time
from pathlib import Path

from framework.packet_capture import (
    Packet,
    PacketCapture,
    PacketFilter,
    decode_packet,
    filter_packets,
)


def _protocol_for_port(port: int, payload: bytes) -> str:
    if port == 13400:
        return "doip"
    if port == 30501:
        return "someip"
    if port == 30490:
        return "sd"
    if port == 30502:
        return "nm"
    if port == 3490:
        return "dlt"
    if port == 22:
        return "ssh"
    return "raw"


def read_pcap(path) -> list[Packet]:
    """Parse a pcap (raw-IP linktype 101 or Ethernet linktype 1)."""
    data = Path(path).read_bytes()
    if len(data) < 24:
        return []
    magic = data[:4]
    endian = "<" if magic == bytes.fromhex("D4C3B2A1") else ">"
    linktype = struct.unpack_from(f"{endian}I", data, 20)[0]
    packets = []
    offset = 24
    while offset + 16 <= len(data):
        sec, usec, incl_len, _orig = struct.unpack_from(
            f"{endian}IIII", data, offset
        )
        offset += 16
        frame = data[offset:offset + incl_len]
        offset += incl_len
        packet = _parse_ip_frame(frame, linktype, sec + usec / 1e6)
        if packet is not None:
            packets.append(packet)
    return packets


def _parse_ip_frame(frame: bytes, linktype: int,
                    timestamp: float) -> Packet | None:
    if linktype == 1:  # Ethernet
        if len(frame) < 14 or frame[12:14] != b"\x08\x00":
            return None
        frame = frame[14:]
    if len(frame) < 20 or frame[0] >> 4 != 4:
        return None
    ihl = (frame[0] & 0x0F) * 4
    proto = frame[9]
    src = socket.inet_ntoa(frame[12:16])
    dst = socket.inet_ntoa(frame[16:20])
    body = frame[ihl:]
    if proto == 17 and len(body) >= 8:  # UDP
        src_port, dst_port = struct.unpack_from(">HH", body, 0)
        payload, transport = body[8:], "udp"
    elif proto == 6 and len(body) >= 20:  # TCP
        src_port, dst_port = struct.unpack_from(">HH", body, 0)
        data_offset = (body[12] >> 4) * 4
        payload, transport = body[data_offset:], "tcp"
    else:
        return None
    protocol = _protocol_for_port(
        dst_port if dst_port in (13400, 30501, 30490, 30502, 3490, 22)
        else src_port,
        payload,
    )
    return Packet(
        timestamp=timestamp, direction="rx", protocol=protocol,
        src_host=src, src_port=src_port, dst_host=dst,
        dst_port=dst_port, transport=transport, payload=payload,
        decoded=decode_packet(protocol, payload),
    )


class TcpdumpRecorder:
    """Start/stop tcpdump recording, then filter the pcap."""

    def __init__(self, ecu_host: str = ""):
        self.ecu_host = ecu_host
        self.path: Path | None = None
        self.mode = "instrumented"  # or "tcpdump"
        self.packets: list[Packet] = []
        self._process: subprocess.Popen | None = None
        self._capture: PacketCapture | None = None

    def start(self, path, bpf: str | None = None,
              interface: str | None = None) -> "TcpdumpRecorder":
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.packets = []
        tcpdump = shutil.which("tcpdump")
        if tcpdump:
            command = [tcpdump, "-n", "-U", "-w", str(self.path)]
            if interface:
                command += ["-i", interface]
            if bpf:
                command.append(bpf)
            elif self.ecu_host:
                command.append(f"host {self.ecu_host}")
            try:
                self._process = subprocess.Popen(
                    command, stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                )
                time.sleep(0.3)
                if self._process.poll() is None:
                    self.mode = "tcpdump"
                    return self
                self._process = None
            except OSError:
                self._process = None
        # Fallback: instrumented sniffer (always available, CI-safe).
        self.mode = "instrumented"
        self._capture = PacketCapture().start()
        return self

    def stop(self) -> list[Packet]:
        if self._process is not None:
            self._process.terminate()
            try:
                self._process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._process.kill()
            self._process = None
            self.packets = read_pcap(self.path) if self.path else []
        elif self._capture is not None:
            self.packets = self._capture.stop()
            if self.path is not None:
                self._capture.export_pcap(self.path)
            self._capture = None
        return self.packets

    def filter(self, packet_filter: PacketFilter | None = None,
               **filter_kwargs) -> list[Packet]:
        """Filter the recorded packets (after stop)."""
        return filter_packets(self.packets, packet_filter, **filter_kwargs)

    def assert_seen(self, packet_filter=None, **filter_kwargs) -> Packet:
        matches = self.filter(packet_filter, **filter_kwargs)
        if not matches:
            raise AssertionError(
                f"no packet matching {filter_kwargs or packet_filter} "
                f"in tcpdump recording {self.path} "
                f"({len(self.packets)} packets, mode={self.mode})"
            )
        return matches[0]

    def export_filtered(self, path, packet_filter=None,
                        **filter_kwargs) -> Path:
        """Write only matching packets to a new pcap."""
        capture = PacketCapture()
        capture.captured = self.filter(packet_filter, **filter_kwargs)
        # export_pcap queries live packets; write directly instead.
        from framework.packet_capture import _ip_frame

        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb") as fh:
            fh.write(struct.pack(
                "<IHHIIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 101
            ))
            for packet in capture.captured:
                frame = _ip_frame(packet)
                sec = int(packet.timestamp)
                usec = int((packet.timestamp - sec) * 1_000_000)
                fh.write(struct.pack(
                    "<IIII", sec, usec, len(frame), len(frame)
                ))
                fh.write(frame)
        return path
