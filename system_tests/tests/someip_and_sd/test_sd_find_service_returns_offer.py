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


class TestSdFindServiceReturnsOffer(BaseTestCase):
    def test_sd_find_service_returns_offer(self):
        entries = self.sd.find_service(SERVICE_ID)
        offers = [e for e in entries if e.entry_type == 0x01]
        assert offers, f"no OfferService in {entries}"
        offer = offers[0]
        assert offer.service_id == SERVICE_ID
        assert offer.instance_id == 0x0001
        assert offer.ttl > 0
        assert offer.endpoint is not None
        _host, port = offer.endpoint
        assert port > 0
