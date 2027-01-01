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


class TestHealthManagerReportsHealthy(BaseTestCase):
    def test_health_manager_reports_healthy(self):
        health = self.diag.read_did_json(0xF103)["health"]
        assert "someip_application" in health
        assert health["someip_application"]["healthy"] is True
