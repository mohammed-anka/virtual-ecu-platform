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


class TestEcuResetReturnsToDefaultSession(BaseTestCase):
    def test_ecu_reset_returns_to_default_session(self):
        self.diag.set_session(0x03)
        self.diag.security_unlock()
        assert self.diag.ecu_reset() == bytes([0x51, 0x01])
        # Security is locked again after reset: routine must be denied.
        self.diag.set_session(0x03)
        with pytest.raises(NegativeResponse) as excinfo:
            self.diag.restart_application("someip_application")
        assert excinfo.value.nrc == 0x33
        # ECU itself is still up and Running.
        assert self.diag.read_did_json(0xF100)["state"] == "Running"
