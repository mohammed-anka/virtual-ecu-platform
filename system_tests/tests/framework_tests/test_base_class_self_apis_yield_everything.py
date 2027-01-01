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


class TestBaseClassSelfApisYieldEverything(BaseTestCase):
    @pytest.mark.requires_capability("diagnostics", "nm")
    @pytest.mark.test_properties(test_type="integration")
    def test_base_class_self_apis_yield_everything(self):
        """BaseTestCase wrapper: self.* carries managers/clients/config."""
        assert self.nm_manager.keepalive_running
        assert self.config.ecu_ip == self.ecu_host
        assert self.ecu_config is self.config
        assert self.diag_port == self.config.diagnostic_port
        assert self.someip_port == self.config.someip_port
        assert self.sd_port == self.config.sd_port
        assert self.target_config.host == self.ecu_host
        assert self.target.config is self.target_config
        self.diagnostic_manager.send_uds("3E 00").validate()
        self.diag.tester_present()
        assert self.ssh_manager.config is self.config
        assert self.someip is not None and self.sd is not None
