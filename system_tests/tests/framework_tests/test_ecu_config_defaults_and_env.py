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


class TestEcuConfigDefaultsAndEnv(BaseTestCase):
    @offline
    def test_ecu_config_defaults_and_env(self):
        from framework.config import EcuConfig

        cfg = EcuConfig.from_env(environ={})
        assert cfg.ssh_user == "root"
        assert cfg.ssh_key_path.endswith("ecu_debug_ed25519")
        assert cfg.ecu_ip == "172.28.0.10"
        assert cfg.diag_ip == cfg.ecu_ip
        assert cfg.diagnostic_address == 0x0001
        assert cfg.tester_address == 0x0E80
        assert cfg.diagnostic_port == 13400
        assert cfg.nm_port == 30502
        assert cfg.nm_valid_payloads == (bytes.fromhex("4E4D3301"),)
        assert cfg.nm_valid_payload == cfg.nm_valid_payloads[0]
        assert cfg.nm_debounce_s == 2.0
        assert cfg.nm_bus_sleep_timeout_s == 5.0
        cfg = EcuConfig.from_env(
            environ={"ECU_HOST": "10.0.0.5", "ECU_DIAG_ADDRESS": "0x0010"})
        assert cfg.ecu_ip == "10.0.0.5"
        assert cfg.diagnostic_address == 0x0010
