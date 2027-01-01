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


class TestAliveCheck(BaseTestCase):
    def test_alive_check(self):
        assert self.diag.alive_check() == 0x0E80
        # Before routing activation the ECU reports address 0x0000.
        client = DiagnosticClient(self.ecu_host, self.diag_port)
        client.connect(activate_routing=False)
        try:
            assert client.alive_check() == 0x0000
        finally:
            client.close()
