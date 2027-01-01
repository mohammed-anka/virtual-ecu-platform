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


class TestCapabilityGatingAndPlan(BaseTestCase):
    @offline
    def test_capability_gating_and_plan(self):
        cfg = resolve_target(environ={})
        assert cfg.missing_capabilities(["diagnostics"]) == ()
        assert cfg.missing_capabilities(["lifecycle", "diagnostics"]) == (
            "lifecycle",)
        plan = cfg.plan()
        assert plan["profile"] == "external"
        assert plan["ports"]["diagnostics_doip_tcp_udp"] == 13400
        assert any("probe plain DoIP" in s for s in plan["steps"])
        json.dumps(plan)  # plan is evidence-safe JSON
