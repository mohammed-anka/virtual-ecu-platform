"""SOME/IP Service Discovery (SOME/IP-SD) over UDP port 30490.

SD messages are SOME/IP messages with Service ID 0xFFFF and Method ID
0x8100. The payload follows AUTOSAR PRS_SOMEIPSDProtocol:

    Flags (8) | Reserved (24) | Length of Entries Array (32) | Entries...
    Length of Options Array (32) | Options...

Each entry is 16 bytes:

    Type (8) | Index 1st Options (8) | Index 2nd Options (8)
    # of Options (4+4) | Service ID (16) | Instance ID (16)
    Major Version (8) | TTL (24) | Minor Version / Eventgroup (32)

Entry types: FindService 0x00, OfferService 0x01,
SubscribeEventgroup 0x06, SubscribeEventgroupAck 0x07.
An IPv4 Endpoint option (type 0x04) carries the service endpoint:
length (16) | type (8) | reserved (8) | IPv4 (32) | reserved (8) |
protocol (8, 0x11 = UDP) | port (16).

On a real vehicle network SD uses multicast 224.0.0.1:30490; the server
joins that group when possible and also answers unicast requests sent
directly to the ECU address, which is how the system tests discover the
service inside Docker / CI.
"""

from __future__ import annotations

import socket
import struct
import threading
import time
from dataclasses import dataclass, field
from enum import IntEnum

from ecu.udp import send_datagram
from ecu.someip.someip import (
    MessageType,
    ReturnCode,
    SomeIpMessage,
    decode_message,
    encode_message,
)

SD_SERVICE_ID = 0xFFFF
SD_METHOD_ID = 0x8100
SD_PORT = 30490
ENTRY = struct.Struct(">BBBBHHBI")  # 16 bytes, TTL packed in 3 of the 4
OPTION_IPV4_ENDPOINT = 0x04
PROTOCOL_UDP = 0x11


class EntryType(IntEnum):
    FIND_SERVICE = 0x00
    OFFER_SERVICE = 0x01
    SUBSCRIBE_EVENTGROUP = 0x06
    SUBSCRIBE_EVENTGROUP_ACK = 0x07


@dataclass
class SdEntry:
    entry_type: int
    service_id: int
    instance_id: int = 0xFFFF
    major_version: int = 1
    ttl: int = 10
    minor_version: int = 0  # eventgroup ID for subscribe entries
    endpoint: tuple[str, int] | None = None


def _encode_entry(entry: SdEntry, option_index: int) -> bytes:
    num_options = 0x10 if entry.endpoint else 0x00  # 1 option in run 1
    return _pack_entry(entry, option_index, num_options)


def _pack_entry(entry: SdEntry, option_index: int, num_options: int) -> bytes:
    return (
        struct.pack(
            ">BBBBHHB",
            int(entry.entry_type),
            option_index,
            0,
            num_options,
            entry.service_id,
            entry.instance_id,
            entry.major_version,
        )
        + (entry.ttl & 0xFFFFFF).to_bytes(3, "big")
        + struct.pack(">I", entry.minor_version)
    )


def _encode_option(endpoint: tuple[str, int]) -> bytes:
    host, port = endpoint
    body = (
        b"\x00"
        + socket.inet_aton(host)
        + b"\x00"
        + bytes([PROTOCOL_UDP])
        + struct.pack(">H", port)
    )
    return struct.pack(">HB", len(body), OPTION_IPV4_ENDPOINT) + body


def encode_sd_payload(entries: list[SdEntry]) -> bytes:
    options: list[bytes] = []
    encoded_entries = b""
    for entry in entries:
        option_index = len(options)
        if entry.endpoint:
            options.append(_encode_option(entry.endpoint))
        encoded_entries += _encode_entry(entry, option_index)
    options_blob = b"".join(options)
    return (
        b"\xc0\x00\x00\x00"  # flags: reboot + unicast supported
        + struct.pack(">I", len(encoded_entries))
        + encoded_entries
        + struct.pack(">I", len(options_blob))
        + options_blob
    )


def decode_sd_payload(payload: bytes) -> list[SdEntry]:
    if len(payload) < 8:
        raise ValueError("SD payload too short")
    entries_length = struct.unpack_from(">I", payload, 4)[0]
    entries_blob = payload[8 : 8 + entries_length]
    options_offset = 8 + entries_length
    options: list[tuple[str, int] | None] = []
    if len(payload) >= options_offset + 4:
        options_length = struct.unpack_from(">I", payload, options_offset)[0]
        options_blob = payload[
            options_offset + 4 : options_offset + 4 + options_length
        ]
        cursor = 0
        while cursor + 3 <= len(options_blob):
            length, option_type = struct.unpack_from(
                ">HB", options_blob, cursor
            )
            body = options_blob[cursor + 3 : cursor + 3 + length]
            if option_type == OPTION_IPV4_ENDPOINT and len(body) >= 9:
                host = socket.inet_ntoa(body[1:5])
                port = struct.unpack_from(">H", body, 7)[0]
                options.append((host, port))
            else:
                options.append(None)
            cursor += 3 + length

    entries: list[SdEntry] = []
    for offset in range(0, len(entries_blob) - 15, 16):
        raw = entries_blob[offset : offset + 16]
        entry_type, index1, _index2, num_options = raw[0], raw[1], raw[2], raw[3]
        service_id, instance_id = struct.unpack_from(">HH", raw, 4)
        major_version = raw[8]
        ttl = int.from_bytes(raw[9:12], "big")
        minor_version = struct.unpack_from(">I", raw, 12)[0]
        endpoint = None
        if num_options >> 4 and index1 < len(options):
            endpoint = options[index1]
        entries.append(
            SdEntry(
                entry_type=entry_type,
                service_id=service_id,
                instance_id=instance_id,
                major_version=major_version,
                ttl=ttl,
                minor_version=minor_version,
                endpoint=endpoint,
            )
        )
    return entries


@dataclass
class _Offer:
    entry: SdEntry
    expires_at: float


class ServiceRegistry:
    """Offered services with TTL expiry."""

    def __init__(self) -> None:
        self._offers: dict[tuple[int, int], _Offer] = {}
        self._lock = threading.Lock()

    def offer(self, entry: SdEntry) -> None:
        with self._lock:
            self._offers[(entry.service_id, entry.instance_id)] = _Offer(
                entry=entry, expires_at=time.monotonic() + entry.ttl
            )

    def entries(self) -> list[SdEntry]:
        with self._lock:
            return [offer.entry for offer in self._offers.values()]

    def find(
        self, service_id: int, instance_id: int = 0xFFFF
    ) -> list[SdEntry]:
        now = time.monotonic()
        with self._lock:
            expired = [
                key
                for key, offer in self._offers.items()
                if offer.expires_at <= now
            ]
            for key in expired:
                del self._offers[key]
            return [
                offer.entry
                for (sid, iid), offer in self._offers.items()
                if sid == service_id
                and (instance_id == 0xFFFF or iid == instance_id)
            ]


class SomeIpSdServer:
    def __init__(
        self,
        bind_host: str,
        port: int = SD_PORT,
        advertised_host: str = "172.28.0.10",
        multicast_group: str | None = "224.0.0.1",
        dlt=None,
        on_subscribe=None,
    ) -> None:
        self._bind_host = bind_host
        self._port = port
        self._advertised_host = advertised_host
        self._multicast_group = multicast_group
        self._dlt = dlt
        self._on_subscribe = on_subscribe
        self.registry = ServiceRegistry()
        self._socket: socket.socket | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._session = 0

    def _bind_socket(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self._bind_host, self._port))
        sock.settimeout(0.2)
        if self._multicast_group:
            try:
                membership = socket.inet_aton(
                    self._multicast_group
                ) + socket.inet_aton("0.0.0.0")
                sock.setsockopt(
                    socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, membership
                )
            except OSError as exc:
                self._log(f"multicast join skipped: {exc}")
        old, self._socket = self._socket, sock
        if old is not None:
            old.close()

    def start(self) -> None:
        self._stop_event.clear()
        self._bind_socket()
        self._thread = threading.Thread(
            target=self._receive_loop, name="someip-sd", daemon=True
        )
        self._thread.start()
        threading.Thread(
            target=self._offer_refresh_loop,
            name="someip-sd-offer",
            daemon=True,
        ).start()
        self._log(f"SOME/IP-SD listening on udp/{self._port}")

    def _offer_refresh_loop(self) -> None:
        """Periodically re-offer services so TTLs never lapse.

        On a vehicle network the offer is multicast to 224.0.0.1:30490;
        here we refresh the registry and attempt the multicast send,
        ignoring failures in restricted environments.
        """
        while not self._stop_event.wait(2.0):
            for entry in self.registry.entries():
                self.registry.offer(entry)
                if self._multicast_group:
                    self._send(
                        [entry],
                        (self._multicast_group, self._port),
                        allow_fallback=False,
                    )

    def stop(self) -> None:
        self._stop_event.set()
        if self._socket:
            self._socket.close()
            self._socket = None
        if self._thread:
            self._thread.join(timeout=2)
            self._thread = None

    def offer_service(
        self,
        service_id: int,
        instance_id: int,
        service_port: int,
        major_version: int = 1,
        minor_version: int = 0,
        ttl: int = 10,
    ) -> SdEntry:
        entry = SdEntry(
            entry_type=EntryType.OFFER_SERVICE,
            service_id=service_id,
            instance_id=instance_id,
            major_version=major_version,
            ttl=ttl,
            minor_version=minor_version,
            endpoint=(self._advertised_host, service_port),
        )
        self.registry.offer(entry)
        self._log(
            f"offering service 0x{service_id:04X} instance "
            f"0x{instance_id:04X} at {self._advertised_host}:{service_port}"
        )
        return entry

    def _receive_loop(self) -> None:
        while not self._stop_event.is_set():
            sock = self._socket
            if sock is None:
                break
            try:
                data, address = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                if self._stop_event.is_set():
                    break
                continue  # socket was rebound after a fallback send
            try:
                message = decode_message(data)
                entries = decode_sd_payload(message.payload)
            except ValueError:
                continue
            if message.service_id != SD_SERVICE_ID:
                continue
            for entry in entries:
                self._handle_entry(entry, address)

    def _handle_entry(
        self, entry: SdEntry, address: tuple[str, int]
    ) -> None:
        if entry.entry_type == EntryType.FIND_SERVICE:
            offers = self.registry.find(entry.service_id, entry.instance_id)
            self._log(
                f"FindService 0x{entry.service_id:04X} from "
                f"{address[0]}:{address[1]} -> {len(offers)} offer(s)"
            )
            if offers:
                self._send(offers, address)
        elif entry.entry_type == EntryType.SUBSCRIBE_EVENTGROUP:
            self._log(
                f"SubscribeEventgroup service=0x{entry.service_id:04X} "
                f"eventgroup={entry.minor_version} from "
                f"{address[0]}:{address[1]}"
            )
            ack = SdEntry(
                entry_type=EntryType.SUBSCRIBE_EVENTGROUP_ACK,
                service_id=entry.service_id,
                instance_id=entry.instance_id,
                major_version=entry.major_version,
                ttl=entry.ttl,
                minor_version=entry.minor_version,
            )
            self._send([ack], address)
            if self._on_subscribe:
                self._on_subscribe(entry, address)

    def _send(
        self,
        entries: list[SdEntry],
        address: tuple[str, int],
        allow_fallback: bool = True,
    ) -> None:
        if not self._socket:
            return
        self._session = (self._session + 1) & 0xFFFF
        message = SomeIpMessage(
            service_id=SD_SERVICE_ID,
            method_id=SD_METHOD_ID,
            client_id=0,
            session_id=self._session,
            message_type=MessageType.NOTIFICATION,
            return_code=ReturnCode.E_OK,
            payload=encode_sd_payload(entries),
        )
        try:
            used_fallback = send_datagram(
                self._socket,
                encode_message(message),
                address,
                allow_fallback=allow_fallback,
            )
        except OSError:
            return
        if used_fallback and not self._stop_event.is_set():
            self._bind_socket()

    def _log(self, message: str) -> None:
        if self._dlt:
            self._dlt.info("SD  ", message)
