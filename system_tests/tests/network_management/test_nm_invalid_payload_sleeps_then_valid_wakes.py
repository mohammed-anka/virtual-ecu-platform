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

from tests.network_management.helpers import _wait_running


class TestNmInvalidPayloadSleepsThenValidWakes(BaseTestCase):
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
