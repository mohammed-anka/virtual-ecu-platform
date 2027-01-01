"""UDS diagnostic client (ISO 14229 over DoIP, ISO 13400-2:2019).

Written from the protocol description in docs/architecture.md, not by
importing ECU code, so the tests verify the wire format independently.
"""

from __future__ import annotations

import json
import socket
import struct

DOIP_HEADER = struct.Struct(">BBHI")


class NegativeResponse(Exception):
    def __init__(self, sid: int, nrc: int) -> None:
        super().__init__(f"NRC 0x{nrc:02X} for SID 0x{sid:02X}")
        self.sid = sid
        self.nrc = nrc


def compute_security_key(seed: int) -> int:
    """Documented seed/key algorithm: rotl32(seed XOR 0xDEADBEEF, 3)."""
    value = (seed ^ 0xDEADBEEF) & 0xFFFFFFFF
    return ((value << 3) | (value >> 29)) & 0xFFFFFFFF


class DiagnosticClient:
    def __init__(self, host: str, port: int = 13400, timeout: float = 5.0):
        self.host = host
        self.port = port
        self.timeout = timeout
        self._socket: socket.socket | None = None

    def connect(self) -> "DiagnosticClient":
        self._socket = socket.create_connection(
            (self.host, self.port), timeout=self.timeout
        )
        self._socket.settimeout(self.timeout)
        return self

    def close(self) -> None:
        if self._socket:
            self._socket.close()
            self._socket = None

    def __enter__(self) -> "DiagnosticClient":
        return self.connect()

    def __exit__(self, *exc) -> None:
        self.close()

    # -- transport ---------------------------------------------------------
    def request(self, uds_payload: bytes) -> bytes:
        """Send one UDS request, return the positive response payload.

        Raises NegativeResponse on a 0x7F response.
        """
        assert self._socket is not None, "not connected"
        frame = DOIP_HEADER.pack(0x03, 0xFC, 0x8001, len(uds_payload))  # ISO 13400-2:2019
        self._socket.sendall(frame + uds_payload)
        header = self._recv_exactly(DOIP_HEADER.size)
        version, inverse, payload_type, length = DOIP_HEADER.unpack(header)
        assert version == 0x03 and inverse == 0xFC, "bad DoIP header (expected ISO 13400-2:2019, version 0x03)"
        assert payload_type == 0x8001, "unexpected DoIP payload type"
        response = self._recv_exactly(length)
        if response and response[0] == 0x7F:
            raise NegativeResponse(response[1], response[2])
        return response

    def _recv_exactly(self, count: int) -> bytes:
        assert self._socket is not None
        data = b""
        while len(data) < count:
            chunk = self._socket.recv(count - len(data))
            if not chunk:
                raise ConnectionError("ECU closed diagnostic connection")
            data += chunk
        return data

    # -- UDS services ---------------------------------------------------------
    def tester_present(self) -> bytes:
        return self.request(bytes([0x3E, 0x00]))

    def set_session(self, session: int) -> bytes:
        return self.request(bytes([0x10, session]))

    def ecu_reset(self) -> bytes:
        return self.request(bytes([0x11, 0x01]))

    def read_did(self, did: int) -> bytes:
        response = self.request(bytes([0x22]) + struct.pack(">H", did))
        assert response[0] == 0x62
        assert struct.unpack_from(">H", response, 1)[0] == did
        return response[3:]

    def read_did_text(self, did: int) -> str:
        return self.read_did(did).decode("ascii")

    def read_did_json(self, did: int) -> dict:
        return json.loads(self.read_did(did).decode("utf-8"))

    def security_unlock(self) -> None:
        seed_response = self.request(bytes([0x27, 0x01]))
        assert seed_response[:2] == bytes([0x67, 0x01])
        seed = struct.unpack_from(">I", seed_response, 2)[0]
        if seed == 0:
            return  # already unlocked
        key = compute_security_key(seed)
        response = self.request(bytes([0x27, 0x02]) + struct.pack(">I", key))
        assert response == bytes([0x67, 0x02])

    def restart_application(self, name: str) -> dict:
        request = (
            bytes([0x31, 0x01])
            + struct.pack(">H", 0xFF01)
            + name.encode("utf-8")
        )
        response = self.request(request)
        assert response[:2] == bytes([0x71, 0x01])
        return json.loads(response[4:].decode("utf-8"))
