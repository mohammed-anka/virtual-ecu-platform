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


class TestVehicleIdentificationWithEid(BaseTestCase):
    def test_vehicle_identification_with_eid(self):
        announcement = discover_vehicle(self.ecu_host, self.diag_port)
        result = udp_request(self.ecu_host, self.diag_port, 0x0002, announcement["eid"])
        assert result is not None
        payload_type, payload = result
        assert payload_type == 0x0004
        assert parse_vehicle_announcement(payload)["eid"] == announcement["eid"]
        # A foreign EID is not answered (silence, per standard).
        assert udp_request(
            self.ecu_host, self.diag_port, 0x0002, b"\xde\xad\xbe\xef\x00\x01",
            timeout=0.5,
        ) is None
