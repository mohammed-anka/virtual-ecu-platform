"""UDS diagnostic services over DoIP (ISO 13400-2:2019) / TCP."""

import socket
import struct

import pytest

from framework.base import BaseTestCase

from clients.diagnostic_client import (
    DiagnosticClient,
    DoIpGenericNack,
    DoIpNack,
    NegativeResponse,
    decode_frame,
    discover_vehicle,
    encode_frame,
    parse_vehicle_announcement,
    udp_request,
)

pytestmark = [
    pytest.mark.diagnostics,
    pytest.mark.requires_capability("diagnostics"),
    pytest.mark.test_properties(test_type="integration"),
]


class TestDiagnosticManagerDictListAndValidation(BaseTestCase):
    def test_diagnostic_manager_dict_list_and_validation(self):
        result = self.diagnostic_manager.send_uds("3E 00")
        assert result.as_dict() == {
            "request": "3E 00", "response": "7E 00",
        }
        assert result.response_list() == [0x7E, 0x00]
        assert result.is_positive_response()
        assert result.is_valid_response()
        assert result.validate() is True

        # Unknown service: negative response returned, not raised.
        result = self.diagnostic_manager.send_uds([0x99, 0x00])
        assert result.is_negative_response
        assert not result.is_positive_response()
        assert result.is_valid_response()
        assert result.nrc == 0x11
        assert result.validate(expect_positive=False) is True
        with pytest.raises(AssertionError):
            result.validate()
