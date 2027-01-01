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


class TestSomeipGetSpeedRoundTrip(BaseTestCase):
    def test_someip_get_speed_round_trip(self):
        response = self.someip.call(METHOD_GET_SPEED)
        assert response.service_id == SERVICE_ID
        assert response.method_id == METHOD_GET_SPEED
        assert response.message_type == MSG_RESPONSE
        assert response.return_code == 0x00
        speed = struct.unpack(">f", response.payload)[0]
        assert 0.0 <= speed <= 250.0
