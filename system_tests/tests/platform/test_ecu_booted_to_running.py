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


class TestEcuBootedToRunning(BaseTestCase):
    def test_ecu_booted_to_running(self):
        state = self.diag.read_did_json(0xF100)
        assert state["state"] == "Running"
        assert state["history"][:3] == ["Off", "Startup", "Running"]
