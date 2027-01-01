"""Pytest configuration for the virtual ECU system tests.

The ECU under test is reached over ethernet/IP, exactly like a real ECU
on a vehicle network:

    ECU_HOST        ECU IP address   (default 172.28.0.10, the fixed
                                      docker-compose address)
    ECU_DIAG_PORT   UDS diagnostics  (default 13400/tcp)
    ECU_SOMEIP_PORT SOME/IP service  (default 30501/udp)
    ECU_SD_PORT     SOME/IP-SD       (default 30490/udp)
    ECU_WAIT_TIMEOUT  seconds to wait for the ECU to boot (default 60)
    ECU_REQUIRE_NATIVE_APPS
                      "1" makes missing/incompatible native apps a
                      failure instead of a skip (set in CI, where the
                      image is built with native apps included)

In CI the GitHub Actions workflow starts the ECU image with
docker compose and then runs pytest with ECU_HOST=172.28.0.10.
Locally you can point ECU_HOST at 127.0.0.1 if the ECU runs on your
workstation (published ports or ``image/run_ecu.sh --local``).
"""

from __future__ import annotations

import os
import time

import pytest

from clients.diagnostic_client import DiagnosticClient
from clients.sd_client import SdClient
from clients.someip_client import SomeIpClient


@pytest.fixture(scope="session")
def ecu_host() -> str:
    return os.environ.get("ECU_HOST", "172.28.0.10")


@pytest.fixture(scope="session")
def diag_port() -> int:
    return int(os.environ.get("ECU_DIAG_PORT", "13400"))


@pytest.fixture(scope="session")
def someip_port() -> int:
    return int(os.environ.get("ECU_SOMEIP_PORT", "30501"))


@pytest.fixture(scope="session")
def sd_port() -> int:
    return int(os.environ.get("ECU_SD_PORT", "30490"))


@pytest.fixture(scope="session", autouse=True)
def ecu_ready(ecu_host: str, diag_port: int) -> None:
    """Wait until the ECU answers TesterPresent and reports Running."""
    timeout = float(os.environ.get("ECU_WAIT_TIMEOUT", "60"))
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with DiagnosticClient(
                ecu_host, diag_port, timeout=2.0
            ) as client:
                client.tester_present()
                state = client.read_did_json(0xF100)
                if state.get("state") == "Running":
                    return
                last_error = RuntimeError(f"ECU state is {state}")
        except Exception as exc:  # noqa: BLE001 - retry until deadline
            last_error = exc
        time.sleep(0.5)
    raise RuntimeError(
        f"ECU at {ecu_host}:{diag_port} not ready within {timeout}s: "
        f"{last_error}"
    )


@pytest.fixture()
def diag(ecu_host: str, diag_port: int):
    client = DiagnosticClient(ecu_host, diag_port).connect()
    yield client
    client.close()


@pytest.fixture()
def someip(ecu_host: str, someip_port: int):
    client = SomeIpClient(ecu_host, someip_port)
    yield client
    client.close()


@pytest.fixture()
def sd(ecu_host: str, sd_port: int):
    client = SdClient(ecu_host, sd_port)
    yield client
    client.close()


@pytest.fixture()
def native_cpu_burnout(diag):
    """cpu_burnout app info from DID 0xF104.

    Locally (no Docker image / native build) the app may be absent:
    skip with instructions. In CI ECU_REQUIRE_NATIVE_APPS=1 turns
    absence or an incompatible target into a hard failure, so the
    native path can never silently stop being tested.
    """
    status = diag.native_apps()
    app = next(
        (a for a in status["apps"] if a["name"] == "cpu_burnout"), None
    )
    problem = None
    if app is None:
        problem = (
            "cpu_burnout not installed on the ECU "
            f"(apps_dir={status.get('apps_dir')!r}); build it with "
            "`cmake --preset linux-x86_64` in native_apps/, install "
            "to dist/, and start the ECU with "
            "ECU_NATIVE_APPS_DIR=native_apps/build/linux-x86_64/dist "
            "(see docs/getting-started.md)"
        )
    elif not app["compatible"]:
        problem = (
            f"cpu_burnout built for {app['built_target']} but ECU "
            f"platform is {status['platform']}"
        )
    if problem:
        if os.environ.get("ECU_REQUIRE_NATIVE_APPS") == "1":
            pytest.fail(problem)
        pytest.skip(problem)
    return app
