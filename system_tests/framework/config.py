"""Tester-side ECU configuration for the framework managers.

One config object carries everything the SSH, diagnostic and NM
managers need, mirroring ``ecu/config/ecu_config.json`` defaults:

    ssh_user=root, ssh_key_path=<repo debug key>, ssh_port=22
    ecu_ip=172.28.0.10, diagnostic_ip=<ecu_ip>,
    diagnostic_address=0x0001, tester_address=0x0E80,
    diagnostic_port=13400, someip_port=30501, sd_port=30490,
    nm_port=30502, nm valid/status payloads, debounce/bus-sleep.

Environment overrides: ECU_HOST, ECU_DIAG_HOST, ECU_DIAG_PORT,
ECU_DIAG_ADDRESS, ECU_TESTER_ADDRESS, ECU_SOMEIP_PORT, ECU_SD_PORT,
ECU_NM_PORT, ECU_SSH_USER, ECU_SSH_PORT, ECU_SSH_KEY_PATH.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SSH_KEY = REPO_ROOT / "system_tests" / "keys" / "ecu_debug_ed25519"

# DEVELOPER: mirror of VALID_PAYLOADS in
# ecu/network_manager/network_manager.py -- add/change payloads in
# both lists.  The framework keep-alive sends the first payload;
# any payload in the list keeps/wakes the ECU.
NM_VALID_PAYLOADS: list[str] = [
    "4E4D3301",
]

# DEVELOPER: mirror of DTC_CATALOG in ecu/fault_memory/fault_memory.py
DTC_CODES: dict[int, str] = {
    0xE10001: "application_crash",
    0xE10002: "health_check_failed",
    0xE20001: "nm_invalid_payload",
    0xE20002: "nm_keepalive_lost",
    0xE30001: "native_app_failed",
    0xE40001: "security_access_failed",
}


@dataclass(frozen=True)
class EcuConfig:
    """Configuration for the current (virtual) ECU."""

    ecu_ip: str = "172.28.0.10"
    ssh_user: str = "root"
    ssh_port: int = 22
    ssh_key_path: str = str(DEFAULT_SSH_KEY)
    diagnostic_ip: str | None = None  # defaults to ecu_ip
    diagnostic_address: int = 0x0001
    tester_address: int = 0x0E80
    diagnostic_port: int = 13400
    someip_port: int = 30501
    sd_port: int = 30490
    nm_port: int = 30502
    dlt_port: int = 3490
    nm_valid_payloads: tuple[bytes, ...] = tuple(
        bytes.fromhex(p) for p in NM_VALID_PAYLOADS
    )
    nm_status_payload: bytes = bytes.fromhex("4E4D3302")
    nm_debounce_s: float = 2.0
    nm_bus_sleep_timeout_s: float = 5.0
    timeout_s: float = 5.0

    @property
    def nm_valid_payload(self) -> bytes:
        """First valid NM payload (the keep-alive payload)."""
        return self.nm_valid_payloads[0]

    @property
    def diag_ip(self) -> str:
        return self.diagnostic_ip or self.ecu_ip

    @classmethod
    def from_env(cls, environ: dict | None = None,
                 **overrides) -> "EcuConfig":
        env = os.environ if environ is None else environ
        values = {}
        mapping = {
            "ecu_ip": ("ECU_HOST", str),
            "diagnostic_ip": ("ECU_DIAG_HOST", str),
            "diagnostic_port": ("ECU_DIAG_PORT", int),
            "diagnostic_address": (
                "ECU_DIAG_ADDRESS", lambda v: int(v, 0)),
            "tester_address": (
                "ECU_TESTER_ADDRESS", lambda v: int(v, 0)),
            "someip_port": ("ECU_SOMEIP_PORT", int),
            "sd_port": ("ECU_SD_PORT", int),
            "nm_port": ("ECU_NM_PORT", int),
            "ssh_user": ("ECU_SSH_USER", str),
            "ssh_port": ("ECU_SSH_PORT", int),
            "ssh_key_path": ("ECU_SSH_KEY_PATH", str),
        }
        for field, (env_name, cast) in mapping.items():
            if env.get(env_name):
                values[field] = cast(env[env_name])
        values.update({k: v for k, v in overrides.items()
                       if v is not None})
        return cls(**values)

    def with_host(self, host: str) -> "EcuConfig":
        return replace(self, ecu_ip=host, diagnostic_ip=None)

    def as_dict(self) -> dict:
        return {
            "ecu_ip": self.ecu_ip,
            "ssh_user": self.ssh_user,
            "ssh_port": self.ssh_port,
            "ssh_key_path": self.ssh_key_path,
            "diagnostic_ip": self.diag_ip,
            "diagnostic_address": f"0x{self.diagnostic_address:04X}",
            "tester_address": f"0x{self.tester_address:04X}",
            "diagnostic_port": self.diagnostic_port,
            "someip_port": self.someip_port,
            "sd_port": self.sd_port,
            "nm_port": self.nm_port,
            "nm_valid_payloads": [
                p.hex().upper() for p in self.nm_valid_payloads
            ],
            "nm_debounce_s": self.nm_debounce_s,
            "nm_bus_sleep_timeout_s": self.nm_bus_sleep_timeout_s,
        }
