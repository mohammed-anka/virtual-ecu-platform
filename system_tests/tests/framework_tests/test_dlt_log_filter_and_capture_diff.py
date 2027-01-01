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


class TestDltLogFilterAndCaptureDiff(BaseTestCase):
    @offline
    def test_dlt_log_filter_and_capture_diff(self):
        records = [
            {"timestamp_s": 1.0, "context": "BOOT", "level": "INFO",
             "message": "booted"},
            {"timestamp_s": 2.0, "context": "DIAG", "level": "WARN",
             "message": "nrc sent"},
        ]
        assert filter_logs(records, context="DIAG") == [records[1]]
        assert filter_logs(records, contains="boot") == [records[0]]

        class FakeTarget:
            def __init__(self):
                self.calls = 0

            def dlt_logs(self):
                self.calls += 1
                return records if self.calls == 1 else records + [
                    {"timestamp_s": 3.0, "context": "EMGR",
                     "level": "INFO", "message": "app restarted"}
                ]

        capture = DltLogCapture(FakeTarget()).start()
        captured = capture.stop()
        assert [r["message"] for r in captured] == ["app restarted"]
        assert capture.assert_contains("restarted")["context"] == "EMGR"
