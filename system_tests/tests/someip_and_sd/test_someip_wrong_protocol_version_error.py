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


class TestSomeipWrongProtocolVersionError(BaseTestCase):
    def test_someip_wrong_protocol_version_error(self):
        response = self.someip.call(METHOD_GET_SPEED, protocol_version=0x02)
        assert response.message_type == MSG_ERROR
        assert response.return_code == 0x06  # E_WRONG_PROTOCOL_VERSION
