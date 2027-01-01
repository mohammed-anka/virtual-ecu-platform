"""NM3 network management: keep-alive, debounce, sleep, wake.

The framework keep-alive (session fixture) sends the valid NM
payload every 0.5 s.  These tests stop it / replace it with an
invalid payload and verify the ECU sleeps after the 2 s debounce
(bus asleep within the 5 s bus-sleep timeout), then wakes on the
valid payload.  Keep-alive is always restored.
"""

import time

import pytest

from framework.base import BaseTestCase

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


class TestNetworkManagement(BaseTestCase):
    def setup(self):
        # Every NM test starts awake with keep-alive running.
        if not self.nm_manager.keepalive_running:
            self.nm_manager.send_valid()
            self.nm_manager.start_keepalive()

    def teardown(self):
        # Always restore keep-alive so later tests see a Running ECU.
        if not self.nm_manager.keepalive_running:
            self.nm_manager.send_valid()
            self.nm_manager.start_keepalive()

    def test_nm_keepalive_keeps_ecu_awake(self):
        assert self.nm_manager.keepalive_running
        assert self.nm_manager.status() == "Awake"
        status = self.diagnostic_manager.network_management_status()
        assert status["nm_state"] == "Awake"
        assert status["debounce_s"] == 2.0
        assert status["bus_sleep_timeout_s"] == 5.0
        # ECU valid-payload list == tester mirror list, in order.
        assert status["valid_payloads"] == [
            payload.hex().upper()
            for payload in self.config.nm_valid_payloads
        ]
        assert self.nm_manager.valid_payloads == list(
            self.config.nm_valid_payloads
        )
        for payload in self.nm_manager.valid_payloads:
            self.nm_manager.send_valid(payload)
        assert self.nm_manager.status() == "Awake"

    def test_nm_invalid_payload_sleeps_then_valid_wakes(self):
        self.nm_manager.stop_keepalive()
        try:
            # Invalid payload instead of the valid keep-alive.
            for _ in range(3):
                self.nm_manager.send_invalid()
                time.sleep(0.3)
            started = time.monotonic()
            assert self.nm_manager.wait_for_state("Sleep", timeout=8) == "Sleep"
            # Debounce 2 s, bus asleep within bus-sleep timeout 5 s
            # (plus scheduling slack).
            assert time.monotonic() - started < 8
        finally:
            self.nm_manager.send_valid()
            self.nm_manager.start_keepalive()
        assert self.nm_manager.wait_for_state("Awake", timeout=8) == "Awake"
        _wait_running(self.diagnostic_manager)

    def test_nm_stopped_keepalive_sleeps_then_valid_wakes(self):
        self.nm_manager.stop_keepalive()
        try:
            assert self.nm_manager.wait_for_state("Sleep", timeout=8) == "Sleep"
        finally:
            self.nm_manager.send_valid()
            self.nm_manager.start_keepalive()
        assert self.nm_manager.wait_for_state("Awake", timeout=8) == "Awake"
        state = _wait_running(self.diagnostic_manager)
        assert state["state"] == "Running"
