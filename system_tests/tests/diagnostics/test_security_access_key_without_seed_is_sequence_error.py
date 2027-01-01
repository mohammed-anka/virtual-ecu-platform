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


class TestSecurityAccessKeyWithoutSeedIsSequenceError(BaseTestCase):
    def test_security_access_key_without_seed_is_sequence_error(self):
        with pytest.raises(NegativeResponse) as excinfo:
            self.diag.request(bytes([0x27, 0x02]) + struct.pack(">I", 0))
        assert excinfo.value.nrc == 0x24  # requestSequenceError
