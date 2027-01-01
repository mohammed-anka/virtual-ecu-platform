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


class TestOutputNodeIdTreeAndRecorder(BaseTestCase):
    @offline
    def test_output_node_id_tree_and_recorder(self, tmp_path):
        """Per-test folder tree from node id + split/full logs."""
        from framework.output import TestOutputRecorder, node_id_to_path

        node = "tests/test_platform.py::TestPlatform::test_x[param]"
        assert node_id_to_path(node).as_posix() == (
            "tests/test_platform.py/TestPlatform/test_x-param"
        )
        recorder = TestOutputRecorder(tmp_path / "output")
        recorder.start("header")

        class Report:
            nodeid = node
            when = "call"
            outcome = "passed"
            duration = 0.25
            sections = [("Captured stdout call", "hello print")]
            longreprtext = ""
            failed = False
            skipped = False

        recorder.record_report(Report())
        recorder.finish("exitstatus=0")
        folder = recorder.test_case_dir(node)
        assert "hello print" in (folder / "execution.log").read_text()
        assert '"outcome": "passed"' in (folder / "result.json").read_text()
        assert "hello print" in recorder.execution_log.read_text()
