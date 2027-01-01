"""On-target native test apps (cpu_burnout) via diagnostics.

The payload runs ON the ECU; the tester only triggers it through
RoutineControl 0xFF10 and reads state/results via DID 0xF104.
Start/stop require extended session + SecurityAccess unlock, and
parameter caps are enforced server-side (duration 1..60 s,
threads 1..64, intensity 1..100 %).
"""

import json
import struct

import pytest

from framework.base import BaseTestCase

from clients.diagnostic_client import NegativeResponse

pytestmark = [
    pytest.mark.native,
    pytest.mark.requires_capability("diagnostics", "native_apps"),
    pytest.mark.test_properties(test_type="integration"),
]

from tests.native_apps.helpers import _unlock, _stop_quietly


class TestNativeAppListContainsCpuBurnout(BaseTestCase):
    def test_native_app_list_contains_cpu_burnout(self):
        status = self.diag.native_apps()
        assert status["platform"]["os"] in ("linux", "qnx")
        assert self.native_cpu_burnout["compatible"] is True
        assert self.native_cpu_burnout["built_target"] == status["platform"]
        assert self.native_cpu_burnout["state"] in (
            "idle",
            "finished",
            "failed",
            "stopped",
        )
