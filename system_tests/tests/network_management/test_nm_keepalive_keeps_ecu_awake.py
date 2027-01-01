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


class TestNmKeepaliveKeepsEcuAwake(BaseTestCase):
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
