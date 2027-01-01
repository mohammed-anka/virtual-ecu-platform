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


class TestInvalidProfileAndPortRejectedBeforeBringUp(BaseTestCase):
    @offline
    def test_invalid_profile_and_port_rejected_before_bring_up(self):
        with pytest.raises(TargetConfigError, match="unknown target"):
            resolve_target("qemu", environ={})
        with pytest.raises(TargetConfigError, match="out of range"):
            resolve_target(environ={}, diag_port=70000)
