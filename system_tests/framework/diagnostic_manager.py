"""Diagnostic manager API: send UDS, get a validated response.

    diag = DiagnosticManager(config)
    result = diag.send_uds("11 01")          # ECUReset hard reset
    result.as_dict()   # {"request": "11 01", "response": "51 01"}
    result.response_list()                    # [0x51, 0x01]
    result.is_positive_response()             # True
    result.validate()                         # True / raises

Negative responses (0x7F) are returned, not raised, so tests can
validate them explicitly.  Transport uses the independent DoIP
client in ``clients/`` (plain DoIP, ISO 13400-2:2019, no TLS).
"""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass

from clients.diagnostic_client import DiagnosticClient, NegativeResponse
from framework.config import EcuConfig


def _to_bytes(payload) -> bytes:
    if isinstance(payload, (bytes, bytearray)):
        return bytes(payload)
    if isinstance(payload, str):
        return bytes.fromhex(payload.replace(" ", "").replace("0x", ""))
    return bytes(payload)  # list/tuple of ints


def _hex(data: bytes) -> str:
    return " ".join(f"{b:02X}" for b in data)


@dataclass(frozen=True)
class DiagnosticResponse:
    request: bytes
    response: bytes

    def as_dict(self) -> dict:
        """{"request": "11 01", "response": "51 01"}"""
        return {
            "request": _hex(self.request),
            "response": _hex(self.response),
        }

    def request_list(self) -> list:
        return list(self.request)

    def response_list(self) -> list:
        """Response as a list of byte values, e.g. [0x51, 0x01]."""
        return list(self.response)

    @property
    def service_id(self) -> int:
        return self.request[0] if self.request else 0

    @property
    def is_negative_response(self) -> bool:
        return bool(self.response) and self.response[0] == 0x7F

    @property
    def nrc(self) -> int | None:
        if self.is_negative_response and len(self.response) >= 3:
            return self.response[2]
        return None

    def is_positive_response(self) -> bool:
        """True when response SID = request SID + 0x40."""
        return (
            bool(self.response)
            and not self.is_negative_response
            and self.response[0] == (self.service_id + 0x40) & 0xFF
        )

    def is_valid_response(self) -> bool:
        """Structurally valid: positive, or a well-formed 0x7F NRC
        for the requested service."""
        if self.is_positive_response():
            return True
        return (
            self.is_negative_response
            and len(self.response) >= 3
            and self.response[1] == self.service_id
        )

    def validate(self, expect_positive: bool = True) -> bool:
        """Validate and return True, or raise AssertionError."""
        if not self.is_valid_response():
            raise AssertionError(
                f"invalid diagnostic response: {self.as_dict()}"
            )
        if expect_positive and not self.is_positive_response():
            raise AssertionError(
                f"expected positive response, got NRC "
                f"0x{self.nrc:02X}: {self.as_dict()}"
            )
        return True


class DiagnosticManager:
    """Send UDS requests to the ECU described by ``EcuConfig``."""

    def __init__(self, config: EcuConfig | None = None) -> None:
        self.config = config or EcuConfig.from_env()
        self._client: DiagnosticClient | None = None

    def connect(self) -> "DiagnosticManager":
        self._client = DiagnosticClient(
            self.config.diag_ip,
            self.config.diagnostic_port,
            timeout=self.config.timeout_s,
            tester_address=self.config.tester_address,
            ecu_address=self.config.diagnostic_address,
        ).connect()
        return self

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    def __enter__(self) -> "DiagnosticManager":
        return self.connect()

    def __exit__(self, *exc) -> None:
        self.close()

    def send_uds(self, payload) -> DiagnosticResponse:
        """Send one UDS request (bytes, hex string, or int list)."""
        request = _to_bytes(payload)
        if self._client is None:
            self.connect()
        try:
            response = self._client.request(request)
        except NegativeResponse as exc:
            response = bytes([0x7F, exc.sid, exc.nrc])
        return DiagnosticResponse(request=request, response=response)

    # Convenience services -------------------------------------------
    def tester_present(self) -> DiagnosticResponse:
        return self.send_uds([0x3E, 0x00])

    def set_session(self, session: int) -> DiagnosticResponse:
        return self.send_uds([0x10, session])

    def ecu_reset(self) -> DiagnosticResponse:
        """UDS 11 01: ECU performs a real restart after replying."""
        return self.send_uds([0x11, 0x01])

    def read_did(self, did: int) -> DiagnosticResponse:
        return self.send_uds(
            bytes([0x22]) + struct.pack(">H", did)
        )

    def read_did_json(self, did: int) -> dict:
        result = self.read_did(did)
        result.validate()
        return json.loads(result.response[3:].decode("utf-8"))

    def ecu_state(self) -> dict:
        return self.read_did_json(0xF100)

    def network_management_status(self) -> dict:
        return self.read_did_json(0xF105)

    # DTC / fault memory (UDS 0x19 + 0x14) ---------------------------
    def fault_memory_status(self) -> dict:
        return self.read_did_json(0xF106)

    def dtc_count(self, status_mask: int = 0xFF) -> int:
        """19 01: number of DTCs matching the status mask."""
        result = self.send_uds([0x19, 0x01, status_mask])
        result.validate()
        return struct.unpack_from(">H", result.response, 4)[0]

    def read_dtcs(self, status_mask: int = 0xFF) -> list[dict]:
        """19 02: [{code, code_hex, name, status}, ...]."""
        from framework.config import DTC_CODES

        result = self.send_uds([0x19, 0x02, status_mask])
        result.validate()
        body = result.response[3:]
        return [
            {
                "code": int.from_bytes(body[i:i + 3], "big"),
                "code_hex": f"0x{int.from_bytes(body[i:i+3], 'big'):06X}",
                "name": DTC_CODES.get(
                    int.from_bytes(body[i:i + 3], "big"), "unknown"
                ),
                "status": body[i + 3],
            }
            for i in range(0, len(body) - 3, 4)
        ]

    def supported_dtcs(self) -> list[dict]:
        """19 0A: whole DTC catalog with current status."""
        from framework.config import DTC_CODES

        result = self.send_uds([0x19, 0x0A])
        result.validate()
        body = result.response[3:]
        return [
            {
                "code": int.from_bytes(body[i:i + 3], "big"),
                "code_hex": f"0x{int.from_bytes(body[i:i+3], 'big'):06X}",
                "name": DTC_CODES.get(
                    int.from_bytes(body[i:i + 3], "big"), "unknown"
                ),
                "status": body[i + 3],
            }
            for i in range(0, len(body) - 3, 4)
        ]

    def dtc_extended_data(self, code: int) -> dict:
        """19 06: extended data record (JSON) for one DTC."""
        result = self.send_uds(
            bytes([0x19, 0x06]) + code.to_bytes(3, "big") + bytes([0xFF])
        )
        result.validate()
        return json.loads(result.response[7:].decode("utf-8"))

    def clear_dtcs(self, group: int = 0xFFFFFF) -> DiagnosticResponse:
        """14: clear DTCs (extended session is entered first)."""
        self.set_session(0x03)
        return self.send_uds(bytes([0x14]) + group.to_bytes(3, "big"))
