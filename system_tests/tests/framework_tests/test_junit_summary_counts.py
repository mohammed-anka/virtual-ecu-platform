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


class TestJunitSummaryCounts(BaseTestCase):
    @offline
    def test_junit_summary_counts(self, tmp_path):
        """Actions summary counts from junit.xml."""
        from framework.summary import render_markdown, summarize

        junit = tmp_path / "junit.xml"
        junit.write_text(
            '<testsuites><testsuite tests="5" failures="1" '
            'errors="1" skipped="1" time="2.5">'
            '<testcase classname="T" name="ok"/>'
            '<testcase classname="T" name="ok2"/>'
            '<testcase classname="T" name="bad"><failure/></testcase>'
            '<testcase classname="T" name="err"><error/></testcase>'
            '<testcase classname="T" name="skip"><skipped/></testcase>'
            "</testsuite></testsuites>"
        )
        summary = summarize(junit)
        assert summary["total"] == 5
        assert summary["passed"] == 2
        assert summary["failed"] == 1
        assert summary["errors"] == 1
        assert summary["skipped"] == 1
        assert summary["failed_tests"] == ["T::bad"]
        assert summary["error_tests"] == ["T::err"]
        markdown = render_markdown(summary)
        assert "| 5 | 2 | 1 | 1 | 1 |" in markdown
        assert "system-test-results" in markdown
        assert [x["result"] for x in summary["tests"]] == [
            "passed", "passed", "failed", "error", "skipped",
        ]
        assert "| 1 | `T::ok` | ✅ passed |" in markdown
        assert "| 3 | `T::bad` | ❌ failed |" in markdown
        assert "| 4 | `T::err` | ⚠️ error |" in markdown
        assert "| 5 | `T::skip` | ⏭️ skipped |" in markdown
