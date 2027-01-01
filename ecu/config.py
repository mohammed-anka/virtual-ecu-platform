"""ECU configuration loading with environment overrides.

Ports and bind address can be overridden through the environment so the
same image runs on the fixed ECU ethernet address in Docker and on
localhost ports during development / CI smoke runs:

    ECU_BIND_HOST, ECU_ADVERTISED_HOST, ECU_DIAG_PORT,
    ECU_SOMEIP_PORT, ECU_SD_PORT, ECU_PERSISTENCY_PATH, ECU_CONFIG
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
    if os.environ.get("ECU_PERSISTENCY_PATH"):
        config.setdefault("persistency", {})["path"] = os.environ[
            "ECU_PERSISTENCY_PATH"
        ]
    return config
