"""DTC / fault memory: UDS 0x19 + 0x14 over DoIP."""

import pytest

from framework.base import BaseTestCase

pytestmark = [
    pytest.mark.diagnostics,
    pytest.mark.requires_capability("diagnostics"),
    pytest.mark.test_properties(test_type="integration"),
]


class TestDtcClearRequiresExtendedSession(BaseTestCase):
    def test_dtc_clear_requires_extended_session(self):
        dm = self.diagnostic_manager
        dm.set_session(0x01)
        result = dm.send_uds([0x14, 0xFF, 0xFF, 0xFF])
        assert result.is_negative_response and result.nrc == 0x22
        unknown = dm.clear_dtcs(0x123456)
        assert unknown.is_negative_response and unknown.nrc == 0x31
