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


class TestSessionControlExtendedAndBack(BaseTestCase):
    def test_session_control_extended_and_back(self):
        response = self.diag.set_session(0x03)
        assert response[:2] == bytes([0x50, 0x03])
        assert len(response) == 6  # + P2/P2* timing
        response = self.diag.set_session(0x01)
        assert response[:2] == bytes([0x50, 0x01])
