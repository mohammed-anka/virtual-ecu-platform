"""NM3 network management: stop keep-alive, ECU ping is lost."""

import time

import pytest

from framework.base import BaseTestCase

pytestmark = [
    pytest.mark.nm,
    pytest.mark.requires_capability("nm"),
    pytest.mark.test_properties(test_type="integration"),
]


class TestNmStopKeepalivePingLost(BaseTestCase):
    def test_nm_stop_keepalive_ping_lost(self):
        nm = self.nm_manager
        assert nm.keepalive_running
        assert self.ping_ecu(), "ECU ping should answer while awake"
        try:
            nm.stop_keepalive()
            state = nm.wait_for_state(
                "Sleep", timeout=nm.config.nm_bus_sleep_timeout_s + 5
            )
            assert state == "Sleep"
            # ECU application ping is lost in Sleep.
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and self.ping_ecu(0.5):
                time.sleep(0.5)
            assert not self.ping_ecu(0.5), (
                "ECU ping still answers after NM keep-alive stopped"
            )
        finally:
            # Wake the ECU and restore framework keep-alive.
            nm.send_valid()
            nm.start_keepalive()
        assert nm.wait_for_state("Awake", timeout=10) == "Awake"
        assert self.ping_ecu()
