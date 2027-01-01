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


class TestSdSubscribeAndSpeedEventNotification(BaseTestCase):
    def test_sd_subscribe_and_speed_event_notification(self):
        entries = self.sd.subscribe_eventgroup(SERVICE_ID, 0x0001, eventgroup=1)
        acks = [e for e in entries if e.entry_type == 0x07]
        assert acks, f"no SubscribeEventgroupAck in {entries}"

        self.someip.set_cruise_target_kmh(40.0)
        try:
            notification = self.sd.receive_notification(timeout=5.0)
            assert notification.service_id == SERVICE_ID
            assert notification.method_id == EVENT_SPEED_CHANGED
            assert notification.message_type == MSG_NOTIFICATION
            speed = struct.unpack(">f", notification.payload)[0]
            assert 0.0 <= speed <= 250.0
        finally:
            self.someip.set_cruise_target_kmh(0.0)
