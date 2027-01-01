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


class TestDiagnosticWrongTargetAddressNacked(BaseTestCase):
    def test_diagnostic_wrong_target_address_nacked(self):
        self.diag.ecu_address = 0x1234  # not this ECU
        with pytest.raises(DoIpNack) as excinfo:
            self.diag.tester_present()
        assert excinfo.value.code == 0x03  # unknown self.target address
