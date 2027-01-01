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


class TestEnvAndExplicitOverridesWinOverProfile(BaseTestCase):
    @offline
    def test_env_and_explicit_overrides_win_over_profile(self):
        env = {"ECU_TARGET": "local", "ECU_HOST": "10.0.0.9",
               "ECU_DIAG_PORT": "14000", "ECU_REQUIRE_NATIVE_APPS": "1"}
        cfg = resolve_target(environ=env)
        assert (cfg.profile, cfg.host, cfg.diag_port) == (
            "local", "10.0.0.9", 14000)
        assert cfg.require_native_apps is True
        cfg = resolve_target("external", environ=env, host="10.0.0.10")
        assert cfg.host == "10.0.0.10"  # explicit beats env
