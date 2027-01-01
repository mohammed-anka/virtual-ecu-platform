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


class TestApplicationDependencyOrder(BaseTestCase):
    def test_application_dependency_order(self):
        apps = self.diag.read_did_json(0xF101)["applications"]
        order = [app["name"] for app in apps]
        assert order.index("dlt_manager") < order.index("someip_sd")
        assert order.index("someip_sd") < order.index("someip_application")
        assert order.index("state_manager") < order.index("diagnostic_manager")
