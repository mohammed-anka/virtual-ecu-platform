"""NM3 network management: keep-alive, debounce, sleep, wake.

The framework keep-alive (session fixture) sends the valid NM
payload every 0.5 s.  These tests stop it / replace it with an
invalid payload and verify the ECU sleeps after the 2 s debounce
(bus asleep within the 5 s bus-sleep timeout), then wakes on the
valid payload.  Keep-alive is always restored.
"""

import time

import pytest

pytestmark = [
    pytest.mark.nm,
    pytest.mark.requires_capability("nm"),
    pytest.mark.test_properties(test_type="integration"),
]


def _wait_running(diagnostic_manager, timeout=15.0):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            state = diagnostic_manager.ecu_state()
            if state.get("state") == "Running":
                return state
            last = state
        except Exception as exc:  # noqa: BLE001 - ECU waking up
            last = exc
            diagnostic_manager.close()
        time.sleep(0.3)
    raise AssertionError(f"ECU did not return to Running: {last}")


def test_nm_keepalive_keeps_ecu_awake(nm_manager, diagnostic_manager):
    assert nm_manager.keepalive_running
    assert nm_manager.status() == "Awake"
    status = diagnostic_manager.network_management_status()
    assert status["nm_state"] == "Awake"
    assert status["debounce_s"] == 2.0
    assert status["bus_sleep_timeout_s"] == 5.0
    assert status["valid_payloads"] == ["4E4D3301"]


def test_nm_invalid_payload_sleeps_then_valid_wakes(
        nm_manager, diagnostic_manager):
    nm_manager.stop_keepalive()
    try:
        # Invalid payload instead of the valid keep-alive.
        for _ in range(3):
            nm_manager.send_invalid()
            time.sleep(0.3)
        started = time.monotonic()
        assert nm_manager.wait_for_state("Sleep", timeout=8) == "Sleep"
        # Debounce 2 s, bus asleep within bus-sleep timeout 5 s
        # (plus scheduling slack).
        assert time.monotonic() - started < 8
    finally:
        nm_manager.send_valid()
        nm_manager.start_keepalive()
    assert nm_manager.wait_for_state("Awake", timeout=8) == "Awake"
    _wait_running(diagnostic_manager)


def test_nm_stopped_keepalive_sleeps_then_valid_wakes(
        nm_manager, diagnostic_manager):
    nm_manager.stop_keepalive()
    try:
        assert nm_manager.wait_for_state("Sleep", timeout=8) == "Sleep"
    finally:
        nm_manager.send_valid()
        nm_manager.start_keepalive()
    assert nm_manager.wait_for_state("Awake", timeout=8) == "Awake"
    state = _wait_running(diagnostic_manager)
    assert state["state"] == "Running"
