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


class TestSecurityAccessSeedKeyUnlock(BaseTestCase):
    def test_security_access_seed_key_unlock(self):
        self.diag.set_session(0x03)
        self.diag.security_unlock()  # raises on failure
        # Second seed request returns zero seed once unlocked.
        response = self.diag.request(bytes([0x27, 0x01]))
        assert struct.unpack_from(">I", response, 2)[0] == 0
