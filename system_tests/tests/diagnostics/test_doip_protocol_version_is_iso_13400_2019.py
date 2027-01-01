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


class TestDoipProtocolVersionIsIso134002019(BaseTestCase):
    def test_doip_protocol_version_is_iso_13400_2019(self):
        """ISO 13400-2:2019 = DoIP protocol version 0x03, inverse 0xFC.

        Full flow at the raw-frame level: routing activation, then a
        diagnostic message answered with ACK + UDS response, every frame
        carrying version 0x03.
        """
        header = struct.Struct(">BBHI")
        with socket.create_connection((self.ecu_host, self.diag_port), timeout=5) as sock:
            # Routing activation: tester 0x0E80, type 0x00, reserved.
            payload = struct.pack(">HB", 0x0E80, 0x00) + b"\x00" * 4
            sock.sendall(header.pack(0x03, 0xFC, 0x0005, len(payload)) + payload)
            raw = sock.recv(64)
            version, inverse, payload_type, length = header.unpack(raw[:8])
            assert (version, inverse, payload_type) == (0x03, 0xFC, 0x0006)
            tester, ecu_addr, code = struct.unpack_from(">HHB", raw, 8)
            assert (tester, ecu_addr, code) == (0x0E80, 0x0001, 0x10)
            # Diagnostic message: source + self.target + TesterPresent.
            payload = struct.pack(">HH", 0x0E80, 0x0001) + bytes([0x3E, 0x00])
            sock.sendall(header.pack(0x03, 0xFC, 0x8001, len(payload)) + payload)
            raw = b""
            while len(raw) < 8 + 5 + 8 + 6:  # ACK frame + response frame
                chunk = sock.recv(64)
                assert chunk, "ECU closed connection"
                raw += chunk
        version, inverse, payload_type, length = header.unpack(raw[:8])
        assert (version, inverse, payload_type) == (0x03, 0xFC, 0x8002)
        assert struct.unpack_from(">HHB", raw, 8) == (0x0001, 0x0E80, 0x00)
        offset = 8 + length
        version, inverse, payload_type, length = header.unpack_from(raw, offset)
        assert (version, inverse, payload_type) == (0x03, 0xFC, 0x8001)
        assert struct.unpack_from(">HH", raw, offset + 8) == (0x0001, 0x0E80)
        assert raw[offset + 12 : offset + 8 + length] == bytes([0x7E, 0x00])
