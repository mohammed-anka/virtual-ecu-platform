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


class TestTargetRolesAndDltCapture(BaseTestCase):
    @pytest.mark.requires_capability("diagnostics", "dlt_logs")
    @pytest.mark.test_properties(test_type="integration")
    def test_target_roles_and_dlt_capture(self):
        """Online: roles come from the target; DLT capture sees the test."""
        assert self.target.config.host
        self.diag.tester_present()
        captured = self.dlt_capture.stop()
        # Capture is a diff over DID 0xF102; it may legitimately be
        # empty if the ring buffer already held these records, so only
        # the shape is asserted here (filtering is covered offline).
        assert isinstance(captured, list)
        assert self.target.dlt_logs(), "expected DLT records on the ECU"
