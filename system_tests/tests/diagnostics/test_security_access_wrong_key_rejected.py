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


class TestSecurityAccessWrongKeyRejected(BaseTestCase):
    def test_security_access_wrong_key_rejected(self):
        self.diag.set_session(0x03)
        seed_response = self.diag.request(bytes([0x27, 0x01]))
        seed = struct.unpack_from(">I", seed_response, 2)[0]
        assert seed != 0
        with pytest.raises(NegativeResponse) as excinfo:
            self.diag.request(bytes([0x27, 0x02]) + struct.pack(">I", 0x01020304))
        assert excinfo.value.nrc == 0x35  # invalidKey
