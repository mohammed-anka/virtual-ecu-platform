"""Packet sniffing + filtering for the testing framework.

Every framework client/manager records the packets it sends and
receives into a session-wide ring buffer (the sniffer).  A test
captures from a marker, then filters by protocol / direction /
port / UDS service / SOME/IP service+method / payload content,
asserts a packet was seen, and exports JSONL or a real ``.pcap``
(synthesised IP/UDP/TCP headers, openable in Wireshark).

Protocols decoded: DoIP (payload type + UDS SID), SOME/IP
(service/method/message type), SOME/IP-SD, NM payloads, SSH/DLT
raw.  ``try_raw_sniff`` additionally attempts an AF_PACKET raw
socket (needs CAP_NET_RAW); instrumented capture always works,
including in CI.
"""

from __future__ import annotations

import json
import re
import socket
import struct
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

_MAX_PACKETS = 20000


@dataclass
class Packet:
    timestamp: float
    direction: str  # "tx" | "rx"
    protocol: str  # doip|someip|sd|nm|ssh|dlt|raw
    src_host: str = ""
    src_port: int = 0
    dst_host: str = ""
    dst_port: int = 0
    transport: str = "udp"  # udp|tcp
    payload: bytes = b""
    decoded: dict = field(default_factory=dict)

    @property
    def payload_hex(self) -> str:
        return self.payload.hex().upper()

    def as_dict(self) -> dict:
        return {
            "timestamp": self.timestamp,
            "direction": self.direction,
            "protocol": self.protocol,
            "transport": self.transport,
            "src": f"{self.src_host}:{self.src_port}",
            "dst": f"{self.dst_host}:{self.dst_port}",
            "length": len(self.payload),
            "payload_hex": self.payload_hex,
            "decoded": self.decoded,
        }


def decode_packet(protocol: str, payload: bytes) -> dict:
    """Best-effort protocol decoding for filtering/display."""
    decoded: dict = {}
    try:
        if protocol == "doip" and len(payload) >= 8:
            payload_type = struct.unpack_from(">H", payload, 2)[0]
            length = struct.unpack_from(">I", payload, 4)[0]
            decoded["doip_payload_type"] = f"0x{payload_type:04X}"
            decoded["doip_length"] = length
            if payload_type == 0x8001 and len(payload) > 12:
                decoded["uds_sid"] = payload[12]
                decoded["uds_hex"] = payload[12:].hex().upper()
        elif protocol in ("someip", "sd") and len(payload) >= 16:
            service, method = struct.unpack_from(">HH", payload, 0)
            decoded["someip_service"] = service
            decoded["someip_method"] = method
            decoded["someip_message_type"] = payload[14]
            decoded["someip_return_code"] = payload[15]
            if service == 0xFFFF:
                decoded["sd"] = True
        elif protocol == "nm":
            decoded["nm_payload"] = payload.hex().upper()
    except (struct.error, IndexError):
        pass
    return decoded


class _Sniffer:
    """Session-wide packet ring buffer (the sniffing tap)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._packets: list[Packet] = []
        self._seq = 0

    def record(self, packet: Packet) -> None:
        with self._lock:
            self._seq += 1
            packet.decoded.setdefault("seq", self._seq)
            self._packets.append(packet)
            if len(self._packets) > _MAX_PACKETS:
                del self._packets[: len(self._packets) - _MAX_PACKETS]

    def marker(self) -> int:
        with self._lock:
            return self._seq

    def since(self, marker: int) -> list[Packet]:
        with self._lock:
            return [
                p for p in self._packets
                if p.decoded.get("seq", 0) > marker
            ]

    def all(self) -> list[Packet]:
        with self._lock:
            return list(self._packets)


SNIFFER = _Sniffer()


def record_packet(direction, protocol, payload, *,
                  src_host="", src_port=0, dst_host="", dst_port=0,
                  transport="udp") -> None:
    """Tap used by framework clients/managers for every packet."""
    try:
        payload = bytes(payload)
        SNIFFER.record(Packet(
            timestamp=time.time(), direction=direction,
            protocol=protocol, src_host=str(src_host),
            src_port=int(src_port or 0), dst_host=str(dst_host),
            dst_port=int(dst_port or 0), transport=transport,
            payload=payload, decoded=decode_packet(protocol, payload),
        ))
    except Exception:  # noqa: BLE001 - sniffing must never break tests
        pass


@dataclass
class PacketFilter:
    protocol: str | None = None
    direction: str | None = None
    port: int | None = None
    host: str | None = None
    contains_hex: str | None = None
    contains_text: str | None = None
    uds_sid: int | None = None
    someip_service: int | None = None
    someip_method: int | None = None
    min_length: int | None = None
    max_length: int | None = None
    hex_regex: str | None = None

    def matches(self, packet: Packet) -> bool:
        if self.protocol and packet.protocol != self.protocol:
            return False
        if self.direction and packet.direction != self.direction:
            return False
        if self.port and self.port not in (
            packet.src_port, packet.dst_port
        ):
            return False
        if self.host and self.host not in (
            packet.src_host, packet.dst_host
        ):
            return False
        if self.contains_hex and (
            self.contains_hex.replace(" ", "").upper()
            not in packet.payload_hex
        ):
            return False
        if self.contains_text and (
            self.contains_text.encode() not in packet.payload
        ):
            return False
        if self.uds_sid is not None and (
            packet.decoded.get("uds_sid") != self.uds_sid
        ):
            return False
        if self.someip_service is not None and (
            packet.decoded.get("someip_service") != self.someip_service
        ):
            return False
        if self.someip_method is not None and (
            packet.decoded.get("someip_method") != self.someip_method
        ):
            return False
        if self.min_length is not None and (
            len(packet.payload) < self.min_length
        ):
            return False
        if self.max_length is not None and (
            len(packet.payload) > self.max_length
        ):
            return False
        if self.hex_regex and not re.search(
            self.hex_regex, packet.payload_hex
        ):
            return False
        return True


def filter_packets(packets, packet_filter: PacketFilter | None = None,
                   **filter_kwargs) -> list[Packet]:
    active = packet_filter or PacketFilter(**filter_kwargs)
    return [p for p in packets if active.matches(p)]


class PacketCapture:
    """Capture from now, filter, assert, export (JSONL / pcap)."""

    def __init__(self) -> None:
        self._marker = SNIFFER.marker()
        self.captured: list[Packet] = []

    def start(self) -> "PacketCapture":
        self._marker = SNIFFER.marker()
        self.captured = []
        return self

    def stop(self) -> list[Packet]:
        self.captured = SNIFFER.since(self._marker)
        return self.captured

    def packets(self) -> list[Packet]:
        """Packets so far (live, without stopping)."""
        return SNIFFER.since(self._marker)

    def query(self, packet_filter=None, **filter_kwargs) -> list[Packet]:
        return filter_packets(
            self.packets(), packet_filter, **filter_kwargs
        )

    def wait_for(self, timeout_s: float = 5.0, packet_filter=None,
                 **filter_kwargs) -> Packet:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            matches = self.query(packet_filter, **filter_kwargs)
            if matches:
                return matches[0]
            time.sleep(0.05)
        raise AssertionError(
            f"no packet matching {filter_kwargs or packet_filter} "
            f"within {timeout_s}s; captured "
            f"{len(self.packets())} packet(s)"
        )

    def assert_seen(self, packet_filter=None, **filter_kwargs) -> Packet:
        matches = self.query(packet_filter, **filter_kwargs)
        if not matches:
            raise AssertionError(
                f"no packet matching {filter_kwargs or packet_filter}; "
                f"captured={ [p.as_dict() for p in self.packets()]!r}"
            )
        return matches[0]

    def export_jsonl(self, path, packet_filter=None,
                     **filter_kwargs) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as fh:
            for packet in self.query(packet_filter, **filter_kwargs):
                fh.write(json.dumps(packet.as_dict()) + "\n")
        return path

    def export_pcap(self, path, packet_filter=None,
                    **filter_kwargs) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        packets = self.query(packet_filter, **filter_kwargs)
        with path.open("wb") as fh:
            # pcap global header, linktype 101 (raw IP)
            fh.write(struct.pack(
                "<IHHIIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 101
            ))
            for packet in packets:
                frame = _ip_frame(packet)
                sec = int(packet.timestamp)
                usec = int((packet.timestamp - sec) * 1_000_000)
                fh.write(struct.pack(
                    "<IIII", sec, usec, len(frame), len(frame)
                ))
                fh.write(frame)
        return path


def _checksum(data: bytes) -> int:
    if len(data) % 2:
        data += b"\x00"
    total = sum(struct.unpack(f">{len(data) // 2}H", data))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return (~total) & 0xFFFF


def _ip_bytes(host: str) -> bytes:
    try:
        return socket.inet_aton(host)
    except (OSError, ValueError):
        return socket.inet_aton("127.0.0.1")


def _ip_frame(packet: Packet) -> bytes:
    src = _ip_bytes(packet.src_host or "127.0.0.1")
    dst = _ip_bytes(packet.dst_host or "127.0.0.1")
    if packet.transport == "tcp":
        header = struct.pack(
            ">HHIIHHHH", packet.src_port or 40000,
            packet.dst_port or 40000, 1, 0, 0x5018, 65535, 0, 0,
        )
        proto = 6
    else:
        header = struct.pack(
            ">HHHH", packet.src_port or 40000,
            packet.dst_port or 40000, 8 + len(packet.payload), 0,
        )
        proto = 17
    total_length = 20 + len(header) + len(packet.payload)
    ip_header = struct.pack(
        ">BBHHHBBH", 0x45, 0, total_length, 0, 0x4000, 64, proto, 0
    ) + src + dst
    ip_header = ip_header[:10] + struct.pack(
        ">H", _checksum(ip_header)
    ) + ip_header[12:]
    return ip_header + header + packet.payload


def try_raw_sniff(interface: str | None = None,
                  duration_s: float = 1.0) -> dict:
    """Attempt AF_PACKET raw sniffing (needs CAP_NET_RAW/root).

    Returns {available, packets, error}; instrumented capture via
    PacketCapture is the always-available path.
    """
    try:
        sock = socket.socket(
            socket.AF_PACKET, socket.SOCK_RAW, socket.htons(0x0003)
        )
    except (AttributeError, OSError) as exc:
        return {"available": False, "packets": 0, "error": str(exc)}
    count = 0
    try:
        if interface:
            sock.bind((interface, 0))
        sock.settimeout(0.2)
        deadline = time.monotonic() + duration_s
        while time.monotonic() < deadline:
            try:
                data, _addr = sock.recvfrom(65535)
            except socket.timeout:
                continue
            count += 1
            record_packet("rx", "raw", data, transport="raw")
    except OSError as exc:
        return {"available": False, "packets": count, "error": str(exc)}
    finally:
        sock.close()
    return {"available": True, "packets": count, "error": ""}
