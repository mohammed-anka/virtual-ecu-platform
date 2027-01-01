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


class TestBaseTestCaseSetupTeardownOrder(BaseTestCase):
    @offline
    def test_base_test_case_setup_teardown_order(self):
        """setup() -> test -> teardown(), teardown even on failure."""
        from framework.base import BaseTestCase

        events = []

        class Dummy(BaseTestCase):
            def setup(self):
                events.append("setup")

            def teardown(self):
                events.append("teardown")

        dummy = Dummy()
        # Drive the autouse fixture generator directly (offline).
        gen = dummy._ecu_base_fixture.__wrapped__(dummy, _OfflineRequest())
        next(gen)
        events.append("test")
        try:
            next(gen)
        except StopIteration:
            pass
        assert events == ["setup", "test", "teardown"]
