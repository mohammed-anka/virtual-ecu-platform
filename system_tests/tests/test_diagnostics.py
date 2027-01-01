"""UDS diagnostic services over DoIP/TCP."""

import struct

import pytest

from clients.diagnostic_client import NegativeResponse

pytestmark = pytest.mark.diagnostics


def test_tester_present(diag):
    assert diag.tester_present() == bytes([0x7E, 0x00])


def test_session_control_extended_and_back(diag):
    response = diag.set_session(0x03)
    assert response[:2] == bytes([0x50, 0x03])
    assert len(response) == 6  # + P2/P2* timing
    response = diag.set_session(0x01)
    assert response[:2] == bytes([0x50, 0x01])


def test_session_control_invalid_subfunction(diag):
    with pytest.raises(NegativeResponse) as excinfo:
        diag.set_session(0x7F)
    assert excinfo.value.sid == 0x10
    assert excinfo.value.nrc == 0x12  # subFunctionNotSupported


def test_read_vin(diag):
    vin = diag.read_did_text(0xF190)
    assert len(vin) == 17
    assert vin.isalnum()


def test_read_software_and_hardware_version(diag):
    assert diag.read_did_text(0xF189)  # SW version, non-empty
    assert diag.read_did_text(0xF191)  # HW version, non-empty
    assert diag.read_did_text(0xF18C)  # serial number, non-empty


def test_read_unknown_did_negative_response(diag):
    with pytest.raises(NegativeResponse) as excinfo:
        diag.read_did(0x1234)
    assert excinfo.value.sid == 0x22
    assert excinfo.value.nrc == 0x31  # requestOutOfRange


def test_unsupported_service_negative_response(diag):
    with pytest.raises(NegativeResponse) as excinfo:
        diag.request(bytes([0x99, 0x00]))
    assert excinfo.value.sid == 0x99
    assert excinfo.value.nrc == 0x11  # serviceNotSupported


def test_security_access_seed_key_unlock(diag):
    diag.set_session(0x03)
    diag.security_unlock()  # raises on failure
    # Second seed request returns zero seed once unlocked.
    response = diag.request(bytes([0x27, 0x01]))
    assert struct.unpack_from(">I", response, 2)[0] == 0


def test_security_access_wrong_key_rejected(diag):
    diag.set_session(0x03)
    seed_response = diag.request(bytes([0x27, 0x01]))
    seed = struct.unpack_from(">I", seed_response, 2)[0]
    assert seed != 0
    with pytest.raises(NegativeResponse) as excinfo:
        diag.request(bytes([0x27, 0x02]) + struct.pack(">I", 0x01020304))
    assert excinfo.value.nrc == 0x35  # invalidKey


def test_security_access_key_without_seed_is_sequence_error(diag):
    with pytest.raises(NegativeResponse) as excinfo:
        diag.request(bytes([0x27, 0x02]) + struct.pack(">I", 0))
    assert excinfo.value.nrc == 0x24  # requestSequenceError


def test_ecu_reset_returns_to_default_session(diag):
    diag.set_session(0x03)
    diag.security_unlock()
    assert diag.ecu_reset() == bytes([0x51, 0x01])
    # Security is locked again after reset: routine must be denied.
    diag.set_session(0x03)
    with pytest.raises(NegativeResponse) as excinfo:
        diag.restart_application("someip_application")
    assert excinfo.value.nrc == 0x33
    # ECU itself is still up and Running.
    assert diag.read_did_json(0xF100)["state"] == "Running"
