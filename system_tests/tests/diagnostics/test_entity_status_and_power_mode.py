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


class TestEntityStatusAndPowerMode(BaseTestCase):
    def test_entity_status_and_power_mode(self):
        status = self.diag.entity_status()  # over TCP
        assert status["node_type"] == 0x01  # DoIP node, not gateway
        assert status["max_open_sockets"] >= 1
        assert status["currently_open_sockets"] >= 1
        assert status["max_data_size"] >= 1024
        assert self.diag.power_mode() == 0x01  # ready
        # Same over UDP.
        result = udp_request(self.ecu_host, self.diag_port, 0x4001)
        assert result is not None and result[0] == 0x4002
        assert result[1][0] == 0x01
        result = udp_request(self.ecu_host, self.diag_port, 0x4003)
        assert result is not None and result[0] == 0x4004
        assert result[1] == bytes([0x01])
