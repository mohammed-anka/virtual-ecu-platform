"""UDS diagnostic services over DoIP (ISO 13400-2:2019) / TCP."""

import socket
import struct

import pytest

from framework.base import BaseTestCase

from clients.diagnostic_client import (
    DiagnosticClient,
    DoIpGenericNack,
    DoIpNack,
    NegativeResponse,
    decode_frame,
    discover_vehicle,
    encode_frame,
    parse_vehicle_announcement,
    udp_request,
)

pytestmark = [
    pytest.mark.diagnostics,
    pytest.mark.requires_capability("diagnostics"),
    pytest.mark.test_properties(test_type="integration"),
]


class TestUnknownPayloadTypeGenericNack(BaseTestCase):
    def test_unknown_payload_type_generic_nack(self):
        with socket.create_connection((self.ecu_host, self.diag_port), timeout=5) as sock:
            sock.sendall(encode_frame(0x1234, b"\x00\x00"))
            data = sock.recv(64)
        payload_type, payload = decode_frame(data)
        assert payload_type == 0x0000
        assert payload == bytes([0x01])  # unknown payload type
