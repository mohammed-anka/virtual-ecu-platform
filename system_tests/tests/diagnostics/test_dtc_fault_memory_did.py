"""DTC / fault memory: UDS 0x19 + 0x14 over DoIP."""

import pytest

from framework.base import BaseTestCase

pytestmark = [
    pytest.mark.diagnostics,
    pytest.mark.requires_capability("diagnostics"),
    pytest.mark.test_properties(test_type="integration"),
]


class TestDtcFaultMemoryDid(BaseTestCase):
    def test_dtc_fault_memory_did(self):
        dm = self.diagnostic_manager
        dm.clear_dtcs()
        status = dm.fault_memory_status()
        assert status["stored_dtcs"] == 0
        assert len(status["catalog"]) >= 6
