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


class TestVehicleIdentificationAnnouncement(BaseTestCase):
    def test_vehicle_identification_announcement(self):
        announcement = discover_vehicle(self.ecu_host, self.diag_port)
        assert announcement is not None
        assert announcement["vin"] == self.diag.read_did_text(0xF190)
        assert announcement["logical_address"] == 0x0001
        assert len(announcement["eid"]) == 6
        assert len(announcement["gid"]) == 6
        assert announcement["further_action_required"] == 0x00
        assert announcement["vin_gid_sync_status"] == 0x00
