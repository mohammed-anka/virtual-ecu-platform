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


class TestReadSoftwareAndHardwareVersion(BaseTestCase):
    def test_read_software_and_hardware_version(self):
        assert self.diag.read_did_text(0xF189)  # SW version, non-empty
        assert self.diag.read_did_text(0xF191)  # HW version, non-empty
        assert self.diag.read_did_text(0xF18C)  # serial number, non-empty
