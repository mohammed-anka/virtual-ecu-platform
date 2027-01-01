"""ECU configuration loading with environment overrides.

Ports and bind address can be overridden through the environment so the
same image runs on the fixed ECU ethernet address in Docker and on
localhost ports during development / CI smoke runs:

    ECU_BIND_HOST, ECU_ADVERTISED_HOST, ECU_DIAG_PORT,
    ECU_SOMEIP_PORT, ECU_SD_PORT, ECU_PERSISTENCY_PATH, ECU_CONFIG,
    ECU_LOGICAL_ADDRESS, ECU_EID, ECU_GID,
    ECU_DOIP_ANNOUNCEMENT_TARGET, ECU_DOIP_ANNOUNCEMENT_ENABLED,
    ECU_NATIVE_APPS_DIR, ECU_PLATFORM_OS, ECU_PLATFORM_ARCH
"""

from __future__ import annotations

import json
import os
from pathlib import Path

DEFAULT_CONFIG = Path(__file__).parent / "config" / "ecu_config.json"


def load_config(path: str | os.PathLike | None = None) -> dict:
    config_path = Path(path or os.environ.get("ECU_CONFIG", DEFAULT_CONFIG))
    with config_path.open(encoding="utf-8") as fh:
        config = json.load(fh)

    net = config.setdefault("network", {})
    if os.environ.get("ECU_BIND_HOST"):
        net["bind_host"] = os.environ["ECU_BIND_HOST"]
    if os.environ.get("ECU_ADVERTISED_HOST"):
        net["advertised_host"] = os.environ["ECU_ADVERTISED_HOST"]
    for env, key in (
        ("ECU_DIAG_PORT", "diagnostic_port"),
        ("ECU_SOMEIP_PORT", "someip_port"),
        ("ECU_SD_PORT", "someip_sd_port"),
    ):
        if os.environ.get(env):
            net[key] = int(os.environ[env])
    diag = config.setdefault("diagnostics", {})
    if os.environ.get("ECU_LOGICAL_ADDRESS"):
        diag["logical_address"] = int(
            os.environ["ECU_LOGICAL_ADDRESS"], 0
        )
    if os.environ.get("ECU_EID"):
        diag["eid"] = os.environ["ECU_EID"]
    if os.environ.get("ECU_GID"):
        diag["gid"] = os.environ["ECU_GID"]
    if os.environ.get("ECU_DOIP_ANNOUNCEMENT_TARGET"):
        diag["announcement_target"] = os.environ[
            "ECU_DOIP_ANNOUNCEMENT_TARGET"
        ]
    if os.environ.get("ECU_DOIP_ANNOUNCEMENT_ENABLED"):
        diag["announcement_enabled"] = os.environ[
            "ECU_DOIP_ANNOUNCEMENT_ENABLED"
        ].lower() not in ("0", "false", "no")
    native = config.setdefault("native_apps", {})
    if os.environ.get("ECU_NATIVE_APPS_DIR"):
        native["dir"] = os.environ["ECU_NATIVE_APPS_DIR"]
    if os.environ.get("ECU_PLATFORM_OS"):
        native["platform_os"] = os.environ["ECU_PLATFORM_OS"]
    if os.environ.get("ECU_PLATFORM_ARCH"):
        native["platform_arch"] = os.environ["ECU_PLATFORM_ARCH"]
    if os.environ.get("ECU_PERSISTENCY_PATH"):
        config.setdefault("persistency", {})["path"] = os.environ[
            "ECU_PERSISTENCY_PATH"
        ]
    return config
