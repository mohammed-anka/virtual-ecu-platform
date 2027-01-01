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


class TestDiagnosticManagerConfigAndDids(BaseTestCase):
    def test_diagnostic_manager_config_and_dids(self):
        assert self.ecu_config.diagnostic_address == 0x0001
        assert self.ecu_config.tester_address == 0x0E80
        assert self.ecu_config.diag_ip == self.ecu_config.ecu_ip
        state = self.diagnostic_manager.ecu_state()
        assert state["state"] == "Running"
        assert state["boot_count"] >= 1
        nm = self.diagnostic_manager.network_management_status()
        assert nm["nm_state"] == "Awake"
