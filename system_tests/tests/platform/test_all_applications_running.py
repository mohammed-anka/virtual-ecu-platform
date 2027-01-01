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


class TestAllApplicationsRunning(BaseTestCase):
    def test_all_applications_running(self):
        apps = self.diag.read_did_json(0xF101)["applications"]
        by_name = {app["name"]: app for app in apps}
        assert EXPECTED_APPS <= set(by_name)
        for name in EXPECTED_APPS:
            assert by_name[name]["state"] == "Running", by_name[name]
