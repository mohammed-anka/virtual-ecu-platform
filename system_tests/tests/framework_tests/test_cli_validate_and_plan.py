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


class TestCliValidateAndPlan(BaseTestCase):
    @offline
    def test_cli_validate_and_plan(self, capsys):
        from framework.cli import main

        assert main(["validate", "--target", "local"]) == 0
        assert "valid" in capsys.readouterr().out
        assert main(["plan", "--target", "docker", "--json"]) == 0
        plan = json.loads(capsys.readouterr().out)
        assert plan["lifecycle"] == "docker-compose"
        assert main(["validate", "--target", "remote"]) == 2
