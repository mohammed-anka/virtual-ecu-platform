"""DTC / fault memory: UDS 0x19 + 0x14 over DoIP."""

import pytest

from framework.base import BaseTestCase

pytestmark = [
    pytest.mark.diagnostics,
    pytest.mark.requires_capability("diagnostics"),
    pytest.mark.test_properties(test_type="integration"),
]


class TestDtcReadInvalidSubfunctionAndUnknown(BaseTestCase):
    def test_dtc_read_invalid_subfunction_and_unknown(self):
        dm = self.diagnostic_manager
        bad = dm.send_uds([0x19, 0x7E, 0xFF])
        assert bad.is_negative_response and bad.nrc == 0x12
        unknown = dm.send_uds([0x19, 0x06, 0x12, 0x34, 0x56, 0xFF])
        assert unknown.is_negative_response and unknown.nrc == 0x31
