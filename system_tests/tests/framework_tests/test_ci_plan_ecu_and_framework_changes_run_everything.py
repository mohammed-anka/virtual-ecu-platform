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


class TestCiPlanEcuAndFrameworkChangesRunEverything(BaseTestCase):
    @offline
    def test_ci_plan_ecu_and_framework_changes_run_everything(self):
        from framework.ci_plan import classify

        for files in (
            ["ecu/someip/someip.py"],
            ["ecu/config/ecu_config.json", "docs/protocols.md"],
            ["image/Dockerfile"],
            [".github/workflows/system-tests.yml"],
            ["system_tests/framework/targets.py"],
            ["system_tests/conftest.py"],
            ["some/unknown/path.bin"],
            [],
        ):
            plan = classify(files)
            assert plan["mode"] == "all", files
            assert plan["run_lint"] and plan["run_native_matrix"]
            assert plan["need_ecu"] and plan["require_native_apps"]
