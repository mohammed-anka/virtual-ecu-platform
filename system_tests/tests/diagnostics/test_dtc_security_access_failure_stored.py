"""DTC / fault memory: UDS 0x19 + 0x14 over DoIP."""

import pytest

from framework.base import BaseTestCase

pytestmark = [
    pytest.mark.diagnostics,
    pytest.mark.requires_capability("diagnostics"),
    pytest.mark.test_properties(test_type="integration"),
]


class TestDtcSecurityAccessFailureStored(BaseTestCase):
    def test_dtc_security_access_failure_stored(self):
        dm = self.diagnostic_manager
        dm.clear_dtcs()
        dm.set_session(0x03)
        seed = dm.send_uds([0x27, 0x01])
        seed.validate()
        wrong = dm.send_uds([0x27, 0x02, 0x00, 0x00, 0x00, 0x00])
        assert wrong.is_negative_response and wrong.nrc == 0x35
        dtcs = dm.read_dtcs(0x08)  # confirmedDTC
        match = [d for d in dtcs if d["name"] == "security_access_failed"]
        assert match and match[0]["status"] & 0x01  # testFailed
        assert dm.dtc_count(0xFF) >= 1
        dm.clear_dtcs()
