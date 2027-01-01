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


class TestCiPlanDocsOnlyRunsNothing(BaseTestCase):
    @offline
    def test_ci_plan_docs_only_runs_nothing(self):
        from framework.ci_plan import classify

        for files in (
            ["docs/testing.md"],
            ["AGENTS.md", "README.md", "docs/architecture.md"],
            ["system_tests/README.md", "native_apps/README.md"],
            ["LICENSE", ".gitignore"],
        ):
            plan = classify(files)
            assert plan["mode"] == "none", files
            assert not plan["run_lint"] and not plan["need_ecu"]
            assert not plan["run_native_matrix"]
