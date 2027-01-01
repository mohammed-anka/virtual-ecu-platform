"""Framework behaviour itself: ITF-style target/capability/evidence.

Most tests here are offline (no ECU needed): they verify profile
resolution, capability gating, plan generation, DLT log filtering
and evidence writing.  One online test exercises the target role
factories and DLT capture against the real ECU.
"""

import json

import pytest

from framework.base import BaseTestCase

from framework.evidence import EvidenceRecorder, TestRecord
from framework.logs import DltLogCapture, filter_logs
from framework.targets import (
    PROFILES,
    CapabilityUnavailable,
    EcuTarget,
    TargetConfigError,
    resolve_target,
)

pytestmark = pytest.mark.framework
offline = pytest.mark.offline


class _OfflineRequest:
    """Minimal request double for driving the base fixture offline."""

    class node:
        keywords = {"offline"}
        nodeid = "offline::dummy"


class TestCiPlanTestChangesRunTargetedSuites(BaseTestCase):
    @offline
    def test_ci_plan_test_changes_run_targeted_suites(self):
        from framework.ci_plan import classify

        plan = classify(["system_tests/tests/diagnostics/test_read_vin.py"])
        assert plan["mode"] == "targeted"
        assert plan["marker"] == "diagnostics"
        assert plan["need_ecu"] and not plan["run_native_matrix"]
        assert not plan["require_native_apps"]

        plan = classify([
            "system_tests/tests/platform/test_ecu_booted_to_running.py",
            "docs/testing.md",
        ])
        assert plan["marker"] == "platform"

        plan = classify(["system_tests/clients/someip_client.py"])
        assert plan["marker"] == "someip"

        plan = classify(["native_apps/cpu_burnout/main.c"])
        assert plan["mode"] == "targeted" and plan["marker"] == "native"
        assert plan["run_native_matrix"] and plan["require_native_apps"]
