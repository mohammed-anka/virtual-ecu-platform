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


class TestSomeIpAndSd(BaseTestCase):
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

    def test_someip_get_speed_round_trip(self):
        response = self.someip.call(METHOD_GET_SPEED)
        assert response.service_id == SERVICE_ID
        assert response.method_id == METHOD_GET_SPEED
        assert response.message_type == MSG_RESPONSE
        assert response.return_code == 0x00
        speed = struct.unpack(">f", response.payload)[0]
        assert 0.0 <= speed <= 250.0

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

    def test_someip_odometer_is_plausible(self):
        odometer = self.someip.get_odometer_km()
        assert odometer > 0.0

    def test_someip_unknown_method_error(self):
        response = self.someip.call(0x0BAD)
        assert response.message_type == MSG_ERROR
        assert response.return_code == 0x03  # E_UNKNOWN_METHOD

    def test_someip_unknown_service_error(self):
        response = self.someip.call(METHOD_GET_SPEED, service_id=0x7777)
        assert response.message_type == MSG_ERROR
        assert response.return_code == 0x02  # E_UNKNOWN_SERVICE

    def test_someip_wrong_protocol_version_error(self):
        response = self.someip.call(METHOD_GET_SPEED, protocol_version=0x02)
        assert response.message_type == MSG_ERROR
        assert response.return_code == 0x06  # E_WRONG_PROTOCOL_VERSION

    def test_someip_invalid_cruise_target_rejected(self):
        response = self.someip.call(0x0002, struct.pack(">f", 999.0))
        assert response.message_type == MSG_ERROR
        assert response.return_code == 0x01  # E_NOT_OK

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
