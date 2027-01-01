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


class TestNativeAppResultsRoutine(BaseTestCase):
    def test_native_app_results_routine(self):
        _unlock(self.diag)
        self.diag.start_native_app(
            "cpu_burnout", duration_sec=1, threads=1, intensity_percent=25
        )
        self.diag.wait_native_app("cpu_burnout", timeout=20)
        info = self.diag.native_app_status("cpu_burnout")
        assert info["state"] == "finished"
        assert info["result"]["status"] == "finished"
        assert info["run_count"] >= 1
