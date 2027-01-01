"""SOME/IP-SD client: FindService / SubscribeEventgroup.

Also receives the resulting event notifications on the same socket,
exactly like a real SOME/IP consumer.
"""

from __future__ import annotations

import socket
import struct
from dataclasses import dataclass

from .someip_client import decode as decode_someip
from .someip_client import encode as encode_someip
from .someip_client import send_datagram

try:
    from framework.packet_capture import record_packet as _record
except Exception:  # noqa: BLE001
    def _record(*args, **kwargs):
        pass

SD_SERVICE_ID = 0xFFFF
SD_METHOD_ID = 0x8100

ENTRY_FIND = 0x00
ENTRY_OFFER = 0x01
ENTRY_SUBSCRIBE = 0x06
ENTRY_SUBSCRIBE_ACK = 0x07


@dataclass
class SdEntry:
    entry_type: int
    service_id: int
    instance_id: int
    major_version: int
    ttl: int
    minor_version: int
    endpoint: tuple[str, int] | None = None


def _encode_entry(
    entry_type: int,
    service_id: int,
    instance_id: int,
    major_version: int = 1,
    ttl: int = 10,
    minor_version: int = 0,
) -> bytes:
    return (
        struct.pack(
            ">BBBBHHB",
            entry_type,
            0,
            0,
            0,
            service_id,
            instance_id,
            major_version,
        )
        + (ttl & 0xFFFFFF).to_bytes(3, "big")
        + struct.pack(">I", minor_version)
    )


def _encode_sd(entries: list[bytes]) -> bytes:
    blob = b"".join(entries)
    return (
        b"\xc0\x00\x00\x00"
        + struct.pack(">I", len(blob))
        + blob
        + struct.pack(">I", 0)
    )


def parse_sd_payload(payload: bytes) -> list[SdEntry]:
    entries_length = struct.unpack_from(">I", payload, 4)[0]
    blob = payload[8 : 8 + entries_length]
    options_offset = 8 + entries_length
    options: list[tuple[str, int] | None] = []
    if len(payload) >= options_offset + 4:
        options_length = struct.unpack_from(
            ">I", payload, options_offset
        )[0]
        options_blob = payload[
            options_offset + 4 : options_offset + 4 + options_length
        ]
        cursor = 0
        while cursor + 3 <= len(options_blob):
            length, option_type = struct.unpack_from(
                ">HB", options_blob, cursor
            )
            body = options_blob[cursor + 3 : cursor + 3 + length]
            if option_type == 0x04 and len(body) >= 9:
                options.append(
                    (
                        socket.inet_ntoa(body[1:5]),
                        struct.unpack_from(">H", body, 7)[0],
                    )
                )
            else:
                options.append(None)
            cursor += 3 + length

    entries = []
    for offset in range(0, len(blob) - 15, 16):
        raw = blob[offset : offset + 16]
        service_id, instance_id = struct.unpack_from(">HH", raw, 4)
        endpoint = None
        if raw[3] >> 4 and raw[1] < len(options):
            endpoint = options[raw[1]]
        entries.append(
            SdEntry(
                entry_type=raw[0],
                service_id=service_id,
                instance_id=instance_id,
                major_version=raw[8],
                ttl=int.from_bytes(raw[9:12], "big"),
                minor_version=struct.unpack_from(">I", raw, 12)[0],
                endpoint=endpoint,
            )
        )
    return entries


class SdClient:
    def __init__(self, host: str, port: int = 30490, timeout: float = 5.0):
        self.host = host
        self.port = port
        self.timeout = timeout
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.settimeout(timeout)
        self._connected_fallback = False

    def close(self) -> None:
        self._socket.close()

    def _send_sd(self, entry: bytes) -> None:
        message = encode_someip(
            SD_SERVICE_ID,
            SD_METHOD_ID,
            _encode_sd([entry]),
            message_type=0x02,  # notification
        )
        if send_datagram(self._socket, message, (self.host, self.port)):
            self._connected_fallback = True

    def _receive_sd(self) -> list[SdEntry]:
        data, _address = self._socket.recvfrom(4096)
        message = decode_someip(data)
        assert message.service_id == SD_SERVICE_ID
        assert message.method_id == SD_METHOD_ID
        return parse_sd_payload(
            data[16 : 16 - 8 + struct.unpack_from(">I", data, 4)[0]]
        )

    def _request_sd(self, entry: bytes) -> list[SdEntry]:
        last_error: Exception | None = None
        for _attempt in range(3):
            try:
                self._send_sd(entry)
                return self._receive_sd()
            except (ConnectionRefusedError, TimeoutError) as exc:
                last_error = exc
                self._socket.close()
                self._socket = socket.socket(
                    socket.AF_INET, socket.SOCK_DGRAM
                )
                self._socket.settimeout(self.timeout)
                self._connected_fallback = False
        raise last_error  # type: ignore[misc]

    def find_service(
        self, service_id: int, instance_id: int = 0xFFFF
    ) -> list[SdEntry]:
        return self._request_sd(
            _encode_entry(ENTRY_FIND, service_id, instance_id)
        )

    def subscribe_eventgroup(
        self, service_id: int, instance_id: int, eventgroup: int = 1
    ) -> list[SdEntry]:
        return self._request_sd(
            _encode_entry(
                ENTRY_SUBSCRIBE,
                service_id,
                instance_id,
                minor_version=eventgroup,
            )
        )

    def receive_notification(self, timeout: float | None = None):
        """Wait for a SOME/IP event notification on this socket."""
        if self._connected_fallback:
            # Notifications come from the SOME/IP port, not the SD port
            # this socket is connected to: rebind the same local port
            # unconnected so they are delivered.
            local_port = self._socket.getsockname()[1]
            self._socket.close()
            self._socket = socket.socket(
                socket.AF_INET, socket.SOCK_DGRAM
            )
            self._socket.setsockopt(
                socket.SOL_SOCKET, socket.SO_REUSEADDR, 1
            )
            self._socket.bind(("0.0.0.0", local_port))
            self._socket.settimeout(self.timeout)
            self._connected_fallback = False
        if timeout is not None:
            self._socket.settimeout(timeout)
        try:
            data, _address = self._socket.recvfrom(4096)
            _record("rx", "sd", data, src_host=self.host,
                    src_port=self.port)
        finally:
            self._socket.settimeout(self.timeout)
        return decode_someip(data)
