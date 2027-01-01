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


class TestDiagnosticBeforeRoutingActivationNacked(BaseTestCase):
    def test_diagnostic_before_routing_activation_nacked(self):
        client = DiagnosticClient(self.ecu_host, self.diag_port)
        client.connect(activate_routing=False)
        try:
            with pytest.raises(DoIpNack) as excinfo:
                client.tester_present()
            assert excinfo.value.code == 0x02  # invalid source address
        finally:
            client.close()
