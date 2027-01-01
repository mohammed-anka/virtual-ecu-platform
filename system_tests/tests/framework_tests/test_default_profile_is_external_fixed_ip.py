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


class TestDefaultProfileIsExternalFixedIp(BaseTestCase):
    @offline
    def test_default_profile_is_external_fixed_ip(self):
        cfg = resolve_target(environ={})
        assert cfg.profile == "external"
        assert cfg.host == "172.28.0.10"
        assert cfg.lifecycle == "external"
        assert "diagnostics" in cfg.capabilities
        assert "lifecycle" not in cfg.capabilities
