"""ITF-style test framework core for the virtual ECU.

Target profiles + capability gating (``targets``), DLT log capture
(``logs``), run evidence (``evidence``) and a small lifecycle CLI
(``cli``: validate/plan/doctor/up/down/test), modelled on Eclipse
S-CORE ITF.  See docs/testing.md for the feature mapping.
"""

from framework.base import BaseTestCase, EcuApiWrapper
from framework.config import EcuConfig
from framework.diagnostic_manager import (
    DiagnosticManager,
    DiagnosticResponse,
)
from framework.evidence import EvidenceRecorder, TestRecord
from framework.nm_manager import NmManager
from framework.ssh_manager import SshManager, SshResult
from framework.logs import DltLogCapture, filter_logs
from framework.targets import (
    PROFILES,
    CapabilityUnavailable,
    EcuTarget,
    TargetConfig,
    TargetConfigError,
    resolve_target,
)

__all__ = [
    "PROFILES",
    "BaseTestCase",
    "EcuApiWrapper",
    "DiagnosticManager",
    "DiagnosticResponse",
    "EcuConfig",
    "NmManager",
    "SshManager",
    "SshResult",
    "CapabilityUnavailable",
    "DltLogCapture",
    "EcuTarget",
    "EvidenceRecorder",
    "TargetConfig",
    "TargetConfigError",
    "TestRecord",
    "filter_logs",
    "resolve_target",
]
