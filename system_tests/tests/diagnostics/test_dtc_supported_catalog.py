"""DTC / fault memory: UDS 0x19 + 0x14 over DoIP."""

import pytest

from framework.base import BaseTestCase

pytestmark = [
    pytest.mark.diagnostics,
    pytest.mark.requires_capability("diagnostics"),
    pytest.mark.test_properties(test_type="integration"),
]


class TestDtcSupportedCatalog(BaseTestCase):
    def test_dtc_supported_catalog(self):
        supported = self.diagnostic_manager.supported_dtcs()
        names = {d["name"] for d in supported}
        assert {
            "application_crash", "health_check_failed",
            "nm_invalid_payload", "nm_keepalive_lost",
            "native_app_failed", "security_access_failed",
        } <= names
        assert all(d["code_hex"].startswith("0xE") for d in supported)
