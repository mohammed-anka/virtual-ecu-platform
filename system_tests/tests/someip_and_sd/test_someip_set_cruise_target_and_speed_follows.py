"""SOME/IP service discovery, method calls and event notifications."""

import struct
import time

import pytest

from framework.base import BaseTestCase

from clients.someip_client import (
    EVENT_SPEED_CHANGED,
    METHOD_GET_SPEED,
    MSG_ERROR,
    MSG_NOTIFICATION,
    MSG_RESPONSE,
    SERVICE_ID,
)

pytestmark = [
    pytest.mark.someip,
    pytest.mark.sd,
    pytest.mark.requires_capability("someip", "sd"),
    pytest.mark.test_properties(test_type="integration"),
]


class TestSomeipSetCruiseTargetAndSpeedFollows(BaseTestCase):
    def test_someip_set_cruise_target_and_speed_follows(self):
        accepted = self.someip.set_cruise_target_kmh(60.0)
        assert accepted == pytest.approx(60.0)
        deadline = time.monotonic() + 10
        speed = self.someip.get_speed_kmh()
        while speed < 50.0 and time.monotonic() < deadline:
            time.sleep(0.25)
            speed = self.someip.get_speed_kmh()
        assert speed >= 50.0
        # Bring the vehicle back to a stop for the next tests.
        self.someip.set_cruise_target_kmh(0.0)
