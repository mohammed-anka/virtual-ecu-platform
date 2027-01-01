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


class TestRemoteProfileRequiresHost(BaseTestCase):
    @offline
    def test_remote_profile_requires_host(self):
        with pytest.raises(TargetConfigError, match="needs a host"):
            resolve_target("remote", environ={})
        cfg = resolve_target("remote", environ={"ECU_HOST": "192.168.1.50"})
        assert cfg.host == "192.168.1.50"
