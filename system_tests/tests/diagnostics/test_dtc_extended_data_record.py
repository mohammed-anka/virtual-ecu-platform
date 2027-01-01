"""DTC / fault memory: UDS 0x19 + 0x14 over DoIP."""

import pytest

from framework.base import BaseTestCase

pytestmark = [
    pytest.mark.diagnostics,
    pytest.mark.requires_capability("diagnostics"),
    pytest.mark.test_properties(test_type="integration"),
]


class TestDtcExtendedDataRecord(BaseTestCase):
    def test_dtc_extended_data_record(self):
        dm = self.diagnostic_manager
        dm.clear_dtcs()
        dm.set_session(0x03)
        dm.send_uds([0x27, 0x01]).validate()
        dm.send_uds([0x27, 0x02, 0, 0, 0, 0])
        data = dm.dtc_extended_data(0xE40001)
        assert data["name"] == "security_access_failed"
        assert data["occurrences"] >= 1
        assert data["status"] & 0x08
        dm.clear_dtcs()
