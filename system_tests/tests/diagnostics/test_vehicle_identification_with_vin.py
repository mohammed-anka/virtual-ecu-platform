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


class TestVehicleIdentificationWithVin(BaseTestCase):
    def test_vehicle_identification_with_vin(self):
        vin = self.diag.read_did_text(0xF190)
        result = udp_request(
            self.ecu_host, self.diag_port, 0x0003, vin.encode("ascii")
        )
        assert result is not None
        assert result[0] == 0x0004
        assert parse_vehicle_announcement(result[1])["vin"] == vin
        assert udp_request(
            self.ecu_host, self.diag_port, 0x0003, b"XXXXXXXXXXXXXXXXX", timeout=0.5
        ) is None
