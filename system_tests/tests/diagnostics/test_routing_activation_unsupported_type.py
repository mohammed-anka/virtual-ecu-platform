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


class TestRoutingActivationUnsupportedType(BaseTestCase):
    def test_routing_activation_unsupported_type(self):
        client = DiagnosticClient(self.ecu_host, self.diag_port)
        client.connect(activate_routing=False)
        try:
            assert client.routing_activation(activation_type=0x42) == 0x06
            # A supported type still activates afterwards.
            assert client.routing_activation(activation_type=0x00) == 0x10
        finally:
            client.close()
