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


class TestUnsupportedServiceNegativeResponse(BaseTestCase):
    def test_unsupported_service_negative_response(self):
        with pytest.raises(NegativeResponse) as excinfo:
            self.diag.request(bytes([0x99, 0x00]))
        assert excinfo.value.sid == 0x99
        assert excinfo.value.nrc == 0x11  # serviceNotSupported
