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


class TestDiagnosticResponseValidationRules(BaseTestCase):
    @offline
    def test_diagnostic_response_validation_rules(self):
        from framework.diagnostic_manager import DiagnosticResponse

        ok = DiagnosticResponse(bytes([0x11, 0x01]), bytes([0x51, 0x01]))
        assert ok.as_dict() == {"request": "11 01", "response": "51 01"}
        assert ok.response_list() == [0x51, 0x01]
        assert ok.is_positive_response() and ok.validate()

        nrc = DiagnosticResponse(bytes([0x99]), bytes([0x7F, 0x99, 0x11]))
        assert nrc.is_negative_response and nrc.nrc == 0x11
        assert nrc.is_valid_response()
        assert not nrc.is_positive_response()

        bad = DiagnosticResponse(bytes([0x11, 0x01]), bytes([0x50, 0x01]))
        assert not bad.is_valid_response()
