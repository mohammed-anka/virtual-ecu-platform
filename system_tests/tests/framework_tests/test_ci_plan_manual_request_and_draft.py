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


class TestCiPlanManualRequestAndDraft(BaseTestCase):
    @offline
    def test_ci_plan_manual_request_and_draft(self):
        from framework.ci_plan import classify

        plan = classify(["docs/testing.md"], manual_suite="diagnostics")
        assert plan["mode"] == "targeted"
        assert plan["marker"] == "diagnostics"

        plan = classify([], manual_suite="offline")
        assert plan["mode"] == "offline" and not plan["need_ecu"]

        plan = classify(["ecu/main.py"], draft=True)
        assert plan["mode"] == "none"

        # Manual request beats draft: tester explicitly asked.
        plan = classify(["ecu/main.py"], manual_suite="all", draft=True)
        assert plan["mode"] == "all"
