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


class TestCpuBurnoutShortRunFinishesWithResult(BaseTestCase):
    def test_cpu_burnout_short_run_finishes_with_result(self):
        _unlock(self.diag)
        started = self.diag.start_native_app(
            "cpu_burnout", duration_sec=2, threads=1, intensity_percent=50
        )
        assert started["state"] == "running"
        finished = self.diag.wait_native_app("cpu_burnout", timeout=20)
        assert finished["state"] == "finished", finished
        assert finished["exit_code"] == 0
        result = finished["result"]
        assert result["app"] == "cpu_burnout"
        assert result["status"] == "finished"
        assert result["threads"] == 1
        assert result["intensity_percent"] == 50
        assert result["iterations"] > 0
        assert 1.5 <= result["duration_sec"] <= 4.0
        assert result["cpu_time_sec"] > 0
