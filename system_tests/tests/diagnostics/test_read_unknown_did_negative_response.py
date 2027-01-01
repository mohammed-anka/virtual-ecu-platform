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


class TestReadUnknownDidNegativeResponse(BaseTestCase):
    def test_read_unknown_did_negative_response(self):
        with pytest.raises(NegativeResponse) as excinfo:
            self.diag.read_did(0x1234)
        assert excinfo.value.sid == 0x22
        assert excinfo.value.nrc == 0x31  # requestOutOfRange
