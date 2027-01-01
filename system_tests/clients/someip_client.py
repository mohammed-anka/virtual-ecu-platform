"""SOME/IP client for VehicleService (independent implementation)."""

from __future__ import annotations

import socket
import struct
from dataclasses import dataclass

try:
    from framework.packet_capture import record_packet as _record
except Exception:  # noqa: BLE001
    def _record(*args, **kwargs):
        pass

HEADER = struct.Struct(">HHIHHBBBB")

SERVICE_ID = 0x1234
METHOD_GET_SPEED = 0x0001
METHOD_SET_CRUISE_TARGET = 0x0002
METHOD_GET_ODOMETER = 0x0003
EVENT_SPEED_CHANGED = 0x8001

def send_datagram(sock, data, address, protocol=None):
    """sendto, with a connected-socket fallback for sandboxed hosts
    that block unconnected UDP sendto. Returns True when the fallback
    connected the socket (it then only receives from that peer)."""
    _record(
        "tx",
        protocol or ("sd" if data[:2] == b"\xff\xff" else "someip"),
        data,
        dst_host=address[0], dst_port=address[1],
    )
    try:
        sock.sendto(data, address)
        return False
    except PermissionError:
        sock.connect(address)
        sock.send(data)
        return True


MSG_REQUEST = 0x00
MSG_NOTIFICATION = 0x02
MSG_RESPONSE = 0x80
MSG_ERROR = 0x81


@dataclass
class SomeIpResponse:
    service_id: int
    method_id: int
    client_id: int
    session_id: int
    message_type: int
    return_code: int
    payload: bytes


def encode(
    service_id: int,
    method_id: int,
    payload: bytes = b"",
    client_id: int = 0x0001,
    session_id: int = 1,
    message_type: int = MSG_REQUEST,
    protocol_version: int = 1,
    interface_version: int = 1,
    return_code: int = 0,
) -> bytes:
    header = HEADER.pack(
        service_id,
        method_id,
        8 + len(payload),
        client_id,
        session_id,
        protocol_version,
        interface_version,
        message_type,
        return_code,
    )
    return header + payload


def decode(data: bytes) -> SomeIpResponse:
    (
        service_id,
        method_id,
        length,
        client_id,
        session_id,
        _protocol,
        _interface,
        message_type,
        return_code,
    ) = HEADER.unpack_from(data)
    return SomeIpResponse(
        service_id=service_id,
        method_id=method_id,
        client_id=client_id,
        session_id=session_id,
        message_type=message_type,
        return_code=return_code,
        payload=data[HEADER.size : HEADER.size - 8 + length],
    )


class SomeIpClient:
    def __init__(self, host: str, port: int = 30501, timeout: float = 5.0):
        self.host = host
        self.port = port
        self.timeout = timeout
        self._session = 0
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.settimeout(timeout)

    def close(self) -> None:
        self._socket.close()

    def call(
        self,
        method_id: int,
        payload: bytes = b"",
        service_id: int = SERVICE_ID,
        protocol_version: int = 1,
    ) -> SomeIpResponse:
        self._session = (self._session + 1) & 0xFFFF
        request = encode(
            service_id,
            method_id,
            payload,
            session_id=self._session,
            protocol_version=protocol_version,
        )
        # UDP is lossy: retry a couple of times on a fresh socket, as a
        # real SOME/IP consumer would.
        last_error: Exception | None = None
        for _attempt in range(3):
            try:
                send_datagram(
                    self._socket, request, (self.host, self.port)
                )
                data, _address = self._socket.recvfrom(4096)
                _record("rx", "someip", data, src_host=self.host,
                        src_port=self.port)
                return decode(data)
            except (ConnectionRefusedError, TimeoutError) as exc:
                last_error = exc
                self._socket.close()
                self._socket = socket.socket(
                    socket.AF_INET, socket.SOCK_DGRAM
                )
                self._socket.settimeout(self.timeout)
        raise last_error  # type: ignore[misc]

    def get_speed_kmh(self) -> float:
        response = self.call(METHOD_GET_SPEED)
        assert response.message_type == MSG_RESPONSE
        assert response.return_code == 0x00
        return struct.unpack(">f", response.payload)[0]

    def set_cruise_target_kmh(self, target: float) -> float:
        response = self.call(
            METHOD_SET_CRUISE_TARGET, struct.pack(">f", target)
        )
        assert response.message_type == MSG_RESPONSE
        assert response.return_code == 0x00
        return struct.unpack(">f", response.payload)[0]

    def get_odometer_km(self) -> float:
        response = self.call(METHOD_GET_ODOMETER)
        assert response.message_type == MSG_RESPONSE
        assert response.return_code == 0x00
        return struct.unpack(">d", response.payload)[0]
