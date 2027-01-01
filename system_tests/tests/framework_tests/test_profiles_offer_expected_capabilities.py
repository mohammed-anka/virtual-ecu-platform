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


class TestProfilesOfferExpectedCapabilities(BaseTestCase):
    @offline
    def test_profiles_offer_expected_capabilities(self):
        assert set(PROFILES) == {"external", "docker", "local", "remote"}
        for name in ("docker", "local"):
            cfg = resolve_target(name, environ={})
            assert "lifecycle" in cfg.capabilities
        local = resolve_target("local", environ={})
        assert local.host == "127.0.0.1"
        # SSH (key-only) + NM on image/bench profiles; local process
        # has NM but no sshd. No TLS anywhere: plain DoIP only.
        for cfg in PROFILES.values():
            assert "tls" not in cfg.capabilities
            assert "nm" in cfg.capabilities
        assert "ssh" in resolve_target("external", environ={}).capabilities
        assert "ssh" in resolve_target("docker", environ={}).capabilities
        assert "ssh" not in local.capabilities
