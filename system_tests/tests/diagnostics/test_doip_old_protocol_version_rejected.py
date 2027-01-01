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


class TestDoipOldProtocolVersionRejected(BaseTestCase):
    def test_doip_old_protocol_version_rejected(self):
        """A 2012-edition frame (version 0x02) must not be answered."""
        header = struct.Struct(">BBHI")
        payload = bytes([0x3E, 0x00])
        with socket.create_connection((self.ecu_host, self.diag_port), timeout=5) as sock:
            sock.sendall(header.pack(0x02, 0xFD, 0x8001, len(payload)) + payload)
            sock.settimeout(2)
            try:
                data = sock.recv(64)
            except (ConnectionResetError, socket.timeout):
                data = b""
        assert data == b""
