"""Platform behaviour: boot state, execution manager, DLT, health."""

import pytest

from framework.base import BaseTestCase

pytestmark = [
    pytest.mark.platform,
    pytest.mark.requires_capability("diagnostics", "dlt_logs"),
    pytest.mark.test_properties(test_type="integration"),
]

EXPECTED_APPS = {
    "dlt_manager",
    "persistency",
    "fault_memory",
    "state_manager",
    "network_manager",
    "health_manager",
    "native_app_manager",
    "someip_sd",
    "someip_application",
    "diagnostic_manager",
}


class TestRestartRequiresSecurityUnlock(BaseTestCase):
    def test_restart_requires_security_unlock(self):
        from clients.diagnostic_client import NegativeResponse

        self.diag.set_session(0x03)
        with pytest.raises(NegativeResponse) as excinfo:
            self.diag.restart_application("someip_application")
        assert excinfo.value.nrc == 0x33  # securityAccessDenied
