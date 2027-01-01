"""DTC / fault memory: UDS 0x19 + 0x14 over DoIP."""

import pytest

from framework.base import BaseTestCase

pytestmark = [
    pytest.mark.diagnostics,
    pytest.mark.requires_capability("diagnostics"),
    pytest.mark.test_properties(test_type="integration"),
]


class TestDtcClearAllAndSingle(BaseTestCase):
    def test_dtc_clear_all_and_single(self):
        dm = self.diagnostic_manager
        dm.clear_dtcs()
        dm.set_session(0x03)
        dm.send_uds([0x27, 0x01]).validate()
        dm.send_uds([0x27, 0x02, 0, 0, 0, 0])
        assert dm.dtc_count() >= 1
        # Clear single DTC, then all.
        assert dm.clear_dtcs(0xE40001).is_positive_response
        assert all(
            d["name"] != "security_access_failed" for d in dm.read_dtcs()
        )
        assert dm.clear_dtcs(0xFFFFFF).is_positive_response
        assert dm.dtc_count() == 0
