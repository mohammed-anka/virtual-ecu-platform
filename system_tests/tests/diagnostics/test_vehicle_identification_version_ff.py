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


class TestVehicleIdentificationVersionFf(BaseTestCase):
    def test_vehicle_identification_version_ff(self):
        """Identification requests may use protocol version 0xFF."""
        header = struct.Struct(">BBHI")
        frame = header.pack(0xFF, 0x00, 0x0001, 0)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(2)
            try:
                sock.sendto(frame, (self.ecu_host, self.diag_port))
            except PermissionError:
                sock.connect((self.ecu_host, self.diag_port))
                sock.send(frame)
            data, _address = sock.recvfrom(4096)
        payload_type, payload = decode_frame(data)  # answer is version 0x03
        assert payload_type == 0x0004
        assert parse_vehicle_announcement(payload)["logical_address"] == 0x0001
