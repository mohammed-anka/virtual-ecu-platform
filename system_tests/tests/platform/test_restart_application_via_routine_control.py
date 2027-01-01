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


class TestRestartApplicationViaRoutineControl(BaseTestCase):
    def test_restart_application_via_routine_control(self):
        self.diag.set_session(0x03)  # extended session
        self.diag.security_unlock()
        info = self.diag.restart_application("someip_application")
        assert info["name"] == "someip_application"
        assert info["state"] == "Running"
        assert info["restart_count"] >= 1
        # Service answers again after the restart.
        assert self.someip.get_speed_kmh() >= 0.0
