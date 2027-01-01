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
    "state_manager",
    "network_manager",
    "health_manager",
    "native_app_manager",
    "someip_sd",
    "someip_application",
    "diagnostic_manager",
}


class TestPlatform(BaseTestCase):
    def test_ecu_booted_to_running(self):
        state = self.diag.read_did_json(0xF100)
        assert state["state"] == "Running"
        assert state["history"][:3] == ["Off", "Startup", "Running"]

    def test_all_applications_running(self):
        apps = self.diag.read_did_json(0xF101)["applications"]
        by_name = {app["name"]: app for app in apps}
        assert EXPECTED_APPS <= set(by_name)
        for name in EXPECTED_APPS:
            assert by_name[name]["state"] == "Running", by_name[name]

    def test_application_dependency_order(self):
        apps = self.diag.read_did_json(0xF101)["applications"]
        order = [app["name"] for app in apps]
        assert order.index("dlt_manager") < order.index("someip_sd")
        assert order.index("someip_sd") < order.index("someip_application")
        assert order.index("state_manager") < order.index("diagnostic_manager")

    def test_dlt_logs_are_queryable(self):
        logs = self.diag.read_did_json(0xF102)["logs"]
        assert logs, "expected DLT log records"
        contexts = {record["context"] for record in logs}
        assert contexts & {"BOOT", "EMGR", "DIAG"}
        for record in logs:
            assert record["level"] in {
                "FATAL", "ERROR", "WARN", "INFO", "DEBUG", "VERBOSE"
            }
            assert record["message"]

    def test_health_manager_reports_healthy(self):
        health = self.diag.read_did_json(0xF103)["health"]
        assert "someip_application" in health
        assert health["someip_application"]["healthy"] is True

    def test_restart_application_via_routine_control(self):
        self.diag.set_session(0x03)  # extended session
        self.diag.security_unlock()
        info = self.diag.restart_application("someip_application")
        assert info["name"] == "someip_application"
        assert info["state"] == "Running"
        assert info["restart_count"] >= 1
        # Service answers again after the restart.
        assert self.someip.get_speed_kmh() >= 0.0

    def test_restart_requires_security_unlock(self):
        from clients.diagnostic_client import NegativeResponse

        self.diag.set_session(0x03)
        with pytest.raises(NegativeResponse) as excinfo:
            self.diag.restart_application("someip_application")
        assert excinfo.value.nrc == 0x33  # securityAccessDenied
