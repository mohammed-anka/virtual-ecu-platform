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


class TestDltLogsAreQueryable(BaseTestCase):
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
