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


class TestEvidenceLevelsWriteJsonAndHtml(BaseTestCase):
    @offline
    def test_evidence_levels_write_json_and_html(self, tmp_path):
        recorder = EvidenceRecorder(
            plan=resolve_target(environ={}).plan(), level="full")
        recorder.record(TestRecord(
            nodeid="tests/test_x.py::test_y", outcome="passed",
            duration_s=0.1, markers=["platform"],
            capabilities=["diagnostics"],
            properties={"test_type": "integration"},
        ))
        written = {p.name for p in recorder.write(tmp_path)}
        assert written == {
            "evidence.json", "evidence.html", "plan.json", "events.jsonl"}
        data = json.loads((tmp_path / "evidence.json").read_text())
        assert data["summary"]["passed"] == 1
        assert data["target_plan"]["profile"] == "external"
        assert "test_y" in (tmp_path / "evidence.html").read_text()

        none = EvidenceRecorder(plan={}, level="none")
        assert none.write(tmp_path / "none") == []
