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


class TestSessionControlInvalidSubfunction(BaseTestCase):
    def test_session_control_invalid_subfunction(self):
        with pytest.raises(NegativeResponse) as excinfo:
            self.diag.set_session(0x7F)
        assert excinfo.value.sid == 0x10
        assert excinfo.value.nrc == 0x12  # subFunctionNotSupported
