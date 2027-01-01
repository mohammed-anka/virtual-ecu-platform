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


class TestDiagnostics(BaseTestCase):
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

    def test_doip_old_protocol_version_rejected(self):
        """A 2012-edition frame (version 0x02) must not be answered."""
        header = struct.Struct(">BBHI")
        payload = bytes([0x3E, 0x00])
        with socket.create_connection((self.ecu_host, self.diag_port), timeout=5) as sock:
            sock.sendall(header.pack(0x02, 0xFD, 0x8001, len(payload)) + payload)
            sock.settimeout(2)
            try:
                data = sock.recv(64)
            except (ConnectionResetError, socket.timeout):
                data = b""
        assert data == b""

    def test_tester_present(self):
        assert self.diag.tester_present() == bytes([0x7E, 0x00])

    def test_session_control_extended_and_back(self):
        response = self.diag.set_session(0x03)
        assert response[:2] == bytes([0x50, 0x03])
        assert len(response) == 6  # + P2/P2* timing
        response = self.diag.set_session(0x01)
        assert response[:2] == bytes([0x50, 0x01])

    def test_session_control_invalid_subfunction(self):
        with pytest.raises(NegativeResponse) as excinfo:
            self.diag.set_session(0x7F)
        assert excinfo.value.sid == 0x10
        assert excinfo.value.nrc == 0x12  # subFunctionNotSupported

    def test_read_vin(self):
        vin = self.diag.read_did_text(0xF190)
        assert len(vin) == 17
        assert vin.isalnum()

    def test_read_software_and_hardware_version(self):
        assert self.diag.read_did_text(0xF189)  # SW version, non-empty
        assert self.diag.read_did_text(0xF191)  # HW version, non-empty
        assert self.diag.read_did_text(0xF18C)  # serial number, non-empty

    def test_read_unknown_did_negative_response(self):
        with pytest.raises(NegativeResponse) as excinfo:
            self.diag.read_did(0x1234)
        assert excinfo.value.sid == 0x22
        assert excinfo.value.nrc == 0x31  # requestOutOfRange

    def test_unsupported_service_negative_response(self):
        with pytest.raises(NegativeResponse) as excinfo:
            self.diag.request(bytes([0x99, 0x00]))
        assert excinfo.value.sid == 0x99
        assert excinfo.value.nrc == 0x11  # serviceNotSupported

    def test_security_access_seed_key_unlock(self):
        self.diag.set_session(0x03)
        self.diag.security_unlock()  # raises on failure
        # Second seed request returns zero seed once unlocked.
        response = self.diag.request(bytes([0x27, 0x01]))
        assert struct.unpack_from(">I", response, 2)[0] == 0

    def test_security_access_wrong_key_rejected(self):
        self.diag.set_session(0x03)
        seed_response = self.diag.request(bytes([0x27, 0x01]))
        seed = struct.unpack_from(">I", seed_response, 2)[0]
        assert seed != 0
        with pytest.raises(NegativeResponse) as excinfo:
            self.diag.request(bytes([0x27, 0x02]) + struct.pack(">I", 0x01020304))
        assert excinfo.value.nrc == 0x35  # invalidKey

    def test_security_access_key_without_seed_is_sequence_error(self):
        with pytest.raises(NegativeResponse) as excinfo:
            self.diag.request(bytes([0x27, 0x02]) + struct.pack(">I", 0))
        assert excinfo.value.nrc == 0x24  # requestSequenceError

    def test_ecu_reset_returns_to_default_session(self):
        self.diag.set_session(0x03)
        self.diag.security_unlock()
        assert self.diag.ecu_reset() == bytes([0x51, 0x01])
        # Security is locked again after reset: routine must be denied.
        self.diag.set_session(0x03)
        with pytest.raises(NegativeResponse) as excinfo:
            self.diag.restart_application("someip_application")
        assert excinfo.value.nrc == 0x33
        # ECU itself is still up and Running.
        assert self.diag.read_did_json(0xF100)["state"] == "Running"


    # -- DoIP entity behaviour (ISO 13400-2:2019) -------------------------------

    def test_vehicle_identification_announcement(self):
        announcement = discover_vehicle(self.ecu_host, self.diag_port)
        assert announcement is not None
        assert announcement["vin"] == self.diag.read_did_text(0xF190)
        assert announcement["logical_address"] == 0x0001
        assert len(announcement["eid"]) == 6
        assert len(announcement["gid"]) == 6
        assert announcement["further_action_required"] == 0x00
        assert announcement["vin_gid_sync_status"] == 0x00

    def test_vehicle_identification_with_eid(self):
        announcement = discover_vehicle(self.ecu_host, self.diag_port)
        result = udp_request(self.ecu_host, self.diag_port, 0x0002, announcement["eid"])
        assert result is not None
        payload_type, payload = result
        assert payload_type == 0x0004
        assert parse_vehicle_announcement(payload)["eid"] == announcement["eid"]
        # A foreign EID is not answered (silence, per standard).
        assert udp_request(
            self.ecu_host, self.diag_port, 0x0002, b"\xde\xad\xbe\xef\x00\x01",
            timeout=0.5,
        ) is None

    def test_vehicle_identification_with_vin(self):
        vin = self.diag.read_did_text(0xF190)
        result = udp_request(
            self.ecu_host, self.diag_port, 0x0003, vin.encode("ascii")
        )
        assert result is not None
        assert result[0] == 0x0004
        assert parse_vehicle_announcement(result[1])["vin"] == vin
        assert udp_request(
            self.ecu_host, self.diag_port, 0x0003, b"XXXXXXXXXXXXXXXXX", timeout=0.5
        ) is None

    def test_vehicle_identification_version_ff(self):
        """Identification requests may use protocol version 0xFF."""
        header = struct.Struct(">BBHI")
        frame = header.pack(0xFF, 0x00, 0x0001, 0)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(2)
            try:
                sock.sendto(frame, (self.ecu_host, self.diag_port))
            except PermissionError:
                sock.connect((self.ecu_host, self.diag_port))
                sock.send(frame)
            data, _address = sock.recvfrom(4096)
        payload_type, payload = decode_frame(data)  # answer is version 0x03
        assert payload_type == 0x0004
        assert parse_vehicle_announcement(payload)["logical_address"] == 0x0001

    def test_routing_activation_success(self):
        client = DiagnosticClient(self.ecu_host, self.diag_port)
        client.connect(activate_routing=False)
        try:
            assert client.routing_activation() == 0x10
            assert client.tester_present() == bytes([0x7E, 0x00])
        finally:
            client.close()

    def test_routing_activation_unsupported_type(self):
        client = DiagnosticClient(self.ecu_host, self.diag_port)
        client.connect(activate_routing=False)
        try:
            assert client.routing_activation(activation_type=0x42) == 0x06
            # A supported type still activates afterwards.
            assert client.routing_activation(activation_type=0x00) == 0x10
        finally:
            client.close()

    def test_diagnostic_before_routing_activation_nacked(self):
        client = DiagnosticClient(self.ecu_host, self.diag_port)
        client.connect(activate_routing=False)
        try:
            with pytest.raises(DoIpNack) as excinfo:
                client.tester_present()
            assert excinfo.value.code == 0x02  # invalid source address
        finally:
            client.close()

    def test_diagnostic_wrong_target_address_nacked(self):
        self.diag.ecu_address = 0x1234  # not this ECU
        with pytest.raises(DoIpNack) as excinfo:
            self.diag.tester_present()
        assert excinfo.value.code == 0x03  # unknown self.target address

    def test_diagnostic_wrong_source_address_nacked(self):
        self.diag.tester_address = 0x0E99  # not the activated address
        with pytest.raises(DoIpNack) as excinfo:
            self.diag.tester_present()
        assert excinfo.value.code == 0x02  # invalid source address

    def test_alive_check(self):
        assert self.diag.alive_check() == 0x0E80
        # Before routing activation the ECU reports address 0x0000.
        client = DiagnosticClient(self.ecu_host, self.diag_port)
        client.connect(activate_routing=False)
        try:
            assert client.alive_check() == 0x0000
        finally:
            client.close()

    def test_diagnostic_ack_precedes_response(self):
        assert self.diag.tester_present() == bytes([0x7E, 0x00])
        assert self.diag.last_ack_code == 0x00

    def test_entity_status_and_power_mode(self):
        status = self.diag.entity_status()  # over TCP
        assert status["node_type"] == 0x01  # DoIP node, not gateway
        assert status["max_open_sockets"] >= 1
        assert status["currently_open_sockets"] >= 1
        assert status["max_data_size"] >= 1024
        assert self.diag.power_mode() == 0x01  # ready
        # Same over UDP.
        result = udp_request(self.ecu_host, self.diag_port, 0x4001)
        assert result is not None and result[0] == 0x4002
        assert result[1][0] == 0x01
        result = udp_request(self.ecu_host, self.diag_port, 0x4003)
        assert result is not None and result[0] == 0x4004
        assert result[1] == bytes([0x01])

    def test_unknown_payload_type_generic_nack(self):
        with socket.create_connection((self.ecu_host, self.diag_port), timeout=5) as sock:
            sock.sendall(encode_frame(0x1234, b"\x00\x00"))
            data = sock.recv(64)
        payload_type, payload = decode_frame(data)
        assert payload_type == 0x0000
        assert payload == bytes([0x01])  # unknown payload type

    def test_diagnostic_manager_dict_list_and_validation(self):
        result = self.diagnostic_manager.send_uds("3E 00")
        assert result.as_dict() == {
            "request": "3E 00", "response": "7E 00",
        }
        assert result.response_list() == [0x7E, 0x00]
        assert result.is_positive_response()
        assert result.is_valid_response()
        assert result.validate() is True

        # Unknown service: negative response returned, not raised.
        result = self.diagnostic_manager.send_uds([0x99, 0x00])
        assert result.is_negative_response
        assert not result.is_positive_response()
        assert result.is_valid_response()
        assert result.nrc == 0x11
        assert result.validate(expect_positive=False) is True
        with pytest.raises(AssertionError):
            result.validate()

    def test_diagnostic_manager_config_and_dids(self):
        assert self.ecu_config.diagnostic_address == 0x0001
        assert self.ecu_config.tester_address == 0x0E80
        assert self.ecu_config.diag_ip == self.ecu_config.ecu_ip
        state = self.diagnostic_manager.ecu_state()
        assert state["state"] == "Running"
        assert state["boot_count"] >= 1
        nm = self.diagnostic_manager.network_management_status()
        assert nm["nm_state"] == "Awake"

    def test_ecu_reset_1101_performs_restart(self):
        """UDS 11 01: positive response, then a real restart."""
        import time

        before = self.diagnostic_manager.ecu_state()
        result = self.diagnostic_manager.send_uds("11 01")
        assert result.as_dict() == {
            "request": "11 01", "response": "51 01",
        }
        assert result.is_positive_response()
        self.diagnostic_manager.close()

        deadline = time.monotonic() + 15
        after = None
        while time.monotonic() < deadline:
            try:
                state = self.diagnostic_manager.ecu_state()
                if (state.get("state") == "Running"
                        and state.get("boot_count", 0)
                        > before.get("boot_count", 0)):
                    after = state
                    break
            except Exception:  # noqa: BLE001 - ECU restarting
                self.diagnostic_manager.close()
            time.sleep(0.3)
        assert after is not None, (
            f"ECU did not restart: before={before}"
        )
        # Services are back after restart.
        assert self.diagnostic_manager.tester_present().validate()
