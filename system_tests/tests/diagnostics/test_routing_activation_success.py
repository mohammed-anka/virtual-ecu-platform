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


class TestRoutingActivationSuccess(BaseTestCase):
    def test_routing_activation_success(self):
        client = DiagnosticClient(self.ecu_host, self.diag_port)
        client.connect(activate_routing=False)
        try:
            assert client.routing_activation() == 0x10
            assert client.tester_present() == bytes([0x7E, 0x00])
        finally:
            client.close()
