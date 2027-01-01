"""Target abstraction for the ECU system tests.

Modelled on Eclipse S-CORE's ITF (Integration Testing Framework):
a test says *what it needs* (capabilities such as ``diagnostics`` or
``native_apps``) and never *how to get it*.  How the ECU is reached
and who starts/stops it is the target profile's business:

==============  ============================  =======================
profile         ECU lifecycle                 default host
==============  ============================  =======================
``external``    none: already running         ``172.28.0.10``
                (CI / docker compose)         (fixed Docker IP)
``docker``      framework runs docker         ``172.28.0.10``
                compose up/down
``local``       framework spawns the ECU      ``127.0.0.1``
                as a local process
``remote``      none: bench / lab ECU,        ``ECU_HOST`` (required)
                reached over the network
==============  ============================  =======================

The same test code runs against every profile; a test that needs a
capability the profile does not offer is skipped (capability
gating), exactly like ITF's ``@requires_capabilities``.

This module is test-side code: it must never import ``ecu/`` code.
Starting the ECU as a subprocess (``local`` profile) is lifecycle
management, not a code dependency; all assertions still go over
Ethernet/IP through the independent clients in ``clients/``.
Diagnostics stay plain DoIP: there is deliberately no TLS
capability and no TLS target option.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

from clients.diagnostic_client import DiagnosticClient
from framework.config import EcuConfig
from clients.sd_client import SdClient
from clients.someip_client import SomeIpClient

REPO_ROOT = Path(__file__).resolve().parents[2]

# Capability names.  Tests declare these with
# @pytest.mark.requires_capability(...); profiles offer a subset.
DIAGNOSTICS = "diagnostics"        # plain DoIP/UDS over TCP+UDP 13400
SOMEIP = "someip"                  # SOME/IP VehicleService
SD = "sd"                          # SOME/IP-SD discovery/subscription
DLT_LOGS = "dlt_logs"              # DLT-style logs via DID 0xF102
NATIVE_APPS = "native_apps"        # on-target payloads via 0xFF10/0xF104
LIFECYCLE = "lifecycle"            # framework can start/stop/restart ECU
SSH = "ssh"                        # key-only root SSH (Paramiko)
NM = "nm"                          # NM3 keep-alive / sleep / wake
# Deliberately NOT offered by any profile (documented non-goals):
#   tls -- plain DoIP only, by project decision.

NETWORK_CAPABILITIES = frozenset(
    {DIAGNOSTICS, SOMEIP, SD, DLT_LOGS, NATIVE_APPS, NM}
)
ALL_CAPABILITIES = NETWORK_CAPABILITIES | {LIFECYCLE, SSH}

LIFECYCLES = ("external", "docker-compose", "local-process")


class TargetConfigError(ValueError):
    """Invalid target profile / configuration (fails before bring-up)."""


class CapabilityUnavailable(RuntimeError):
    """The active target does not offer a requested capability."""


@dataclass(frozen=True)
class TargetConfig:
    """Resolved, validated description of one test target."""

    profile: str
    host: str
    diag_port: int = 13400
    someip_port: int = 30501
    sd_port: int = 30490
    lifecycle: str = "external"
    capabilities: frozenset = NETWORK_CAPABILITIES
    wait_timeout: float = 60.0
    require_native_apps: bool = False
    keep_target: bool = False
    description: str = ""

    def validate(self) -> "TargetConfig":
        if self.lifecycle not in LIFECYCLES:
            raise TargetConfigError(
                f"unknown lifecycle {self.lifecycle!r}; "
                f"expected one of {LIFECYCLES}"
            )
        if not self.host:
            raise TargetConfigError(
                f"target profile {self.profile!r} needs a host: "
                "set ECU_HOST or pass --ecu-host"
            )
        for name, port in (
            ("diag_port", self.diag_port),
            ("someip_port", self.someip_port),
            ("sd_port", self.sd_port),
        ):
            if not 1 <= int(port) <= 65535:
                raise TargetConfigError(f"{name} out of range: {port}")
        if self.wait_timeout <= 0:
            raise TargetConfigError(
                f"wait_timeout must be positive: {self.wait_timeout}"
            )
        unknown = set(self.capabilities) - ALL_CAPABILITIES
        if unknown:
            raise TargetConfigError(
                f"unknown capabilities: {sorted(unknown)}"
            )
        return self

    def missing_capabilities(self, required) -> tuple:
        return tuple(sorted(set(required) - set(self.capabilities)))

    def plan(self) -> dict:
        """Deterministic, printable bring-up plan (ITF ``itf plan``).

        Contains no secrets; safe to write into evidence artifacts.
        """
        steps = []
        if self.lifecycle == "docker-compose":
            steps.append("docker compose up -d (image/docker-compose.yml)")
        elif self.lifecycle == "local-process":
            steps.append("spawn ECU process (python -m ecu.main)")
        else:
            steps.append("observe already-running ECU (no lifecycle)")
        steps.append(
            f"probe plain DoIP at {self.host}:{self.diag_port} "
            "until TesterPresent answers and DID 0xF100 = Running"
        )
        steps.append("run tests (capability-gated)")
        steps.append(
            "keep target running (--ecu-keep-target)"
            if self.keep_target or self.lifecycle == "external"
            else "tear target down"
        )
        return {
            "profile": self.profile,
            "description": self.description,
            "host": self.host,
            "ports": {
                "diagnostics_doip_tcp_udp": self.diag_port,
                "someip_udp": self.someip_port,
                "someip_sd_udp": self.sd_port,
                "nm3_udp": 30502,
                "ssh_tcp": 22,
            },
            "lifecycle": self.lifecycle,
            "capabilities": sorted(self.capabilities),
            "wait_timeout_s": self.wait_timeout,
            "require_native_apps": self.require_native_apps,
            "keep_target": self.keep_target,
            "steps": steps,
        }


PROFILES: dict[str, TargetConfig] = {
    "external": TargetConfig(
        profile="external",
        host="172.28.0.10",
        lifecycle="external",
        capabilities=NETWORK_CAPABILITIES | {SSH},
        description="ECU already running (CI starts it with docker "
        "compose); framework only probes it. Default profile.",
    ),
    "docker": TargetConfig(
        profile="docker",
        host="172.28.0.10",
        lifecycle="docker-compose",
        capabilities=NETWORK_CAPABILITIES | {LIFECYCLE, SSH},
        description="Framework brings the Docker ECU up/down itself "
        "via image/docker-compose.yml at the fixed IP.",
    ),
    "local": TargetConfig(
        profile="local",
        host="127.0.0.1",
        lifecycle="local-process",
        capabilities=NETWORK_CAPABILITIES | {LIFECYCLE},
        description="Framework spawns the ECU as a local process "
        "(no Docker) and stops it after the session.",
    ),
    "remote": TargetConfig(
        profile="remote",
        host="",
        lifecycle="external",
        capabilities=NETWORK_CAPABILITIES | {SSH},
        description="Bench/lab ECU reached over the network; "
        "ECU_HOST (or --ecu-host) is required, no lifecycle.",
    ),
}


def resolve_target(
    profile: str | None = None,
    *,
    environ: dict | None = None,
    host: str | None = None,
    diag_port: int | None = None,
    someip_port: int | None = None,
    sd_port: int | None = None,
    wait_timeout: float | None = None,
    keep_target: bool | None = None,
) -> TargetConfig:
    """Resolve profile + environment + explicit overrides.

    Precedence (highest first): explicit argument, environment
    variable, profile default -- the same shape as ITF's target-file
    discovery (CLI > env > config file).  Environment variables keep
    their historical names (``ECU_HOST`` etc.) so CI is unchanged;
    ``ECU_TARGET`` selects the profile.
    """
    env = os.environ if environ is None else environ
    name = profile or env.get("ECU_TARGET") or "external"
    if name not in PROFILES:
        raise TargetConfigError(
            f"unknown target profile {name!r}; "
            f"expected one of {sorted(PROFILES)}"
        )
    cfg = PROFILES[name]

    def pick(value, env_name, current, cast):
        if value is not None:
            return cast(value)
        if env.get(env_name):
            return cast(env[env_name])
        return current

    cfg = replace(
        cfg,
        host=pick(host, "ECU_HOST", cfg.host, str),
        diag_port=pick(diag_port, "ECU_DIAG_PORT", cfg.diag_port, int),
        someip_port=pick(
            someip_port, "ECU_SOMEIP_PORT", cfg.someip_port, int
        ),
        sd_port=pick(sd_port, "ECU_SD_PORT", cfg.sd_port, int),
        wait_timeout=pick(
            wait_timeout, "ECU_WAIT_TIMEOUT", cfg.wait_timeout, float
        ),
        require_native_apps=env.get("ECU_REQUIRE_NATIVE_APPS") == "1",
        keep_target=bool(keep_target),
    )
    return cfg.validate()


@dataclass
class EcuTarget:
    """A live target: lifecycle + role factories (``target.diag()``).

    Roles mirror ITF: tests ask the target for what they need
    (``target.diag()``, ``target.someip()``, ``target.sd()``,
    ``target.dlt_logs()``) instead of knowing addresses.
    """

    config: TargetConfig
    _process: subprocess.Popen | None = field(default=None, repr=False)
    _log_file: object = field(default=None, repr=False)
    _brought_up: bool = field(default=False, repr=False)

    def ecu_config(self) -> EcuConfig:
        """Manager configuration derived from this target."""
        return EcuConfig.from_env(
            ecu_ip=self.config.host,
            diagnostic_port=self.config.diag_port,
            someip_port=self.config.someip_port,
            sd_port=self.config.sd_port,
        )

    # -- roles -----------------------------------------------------
    def diag(self) -> DiagnosticClient:
        return DiagnosticClient(
            self.config.host, self.config.diag_port
        ).connect()

    def someip(self) -> SomeIpClient:
        return SomeIpClient(self.config.host, self.config.someip_port)

    def sd(self) -> SdClient:
        return SdClient(self.config.host, self.config.sd_port)

    def diagnostics(self):
        """DiagnosticManager API (send UDS, validated response)."""
        from framework.diagnostic_manager import DiagnosticManager

        return DiagnosticManager(self.ecu_config())

    def ssh(self):
        """SshManager API (Paramiko, key-only root)."""
        if SSH not in self.config.capabilities:
            raise CapabilityUnavailable(
                f"target profile {self.config.profile!r} has no "
                "'ssh' capability (no sshd on this target)"
            )
        from framework.ssh_manager import SshManager

        return SshManager(self.ecu_config())

    def nm(self):
        """NmManager API (NM3 keep-alive / sleep / wake)."""
        from framework.nm_manager import NmManager

        return NmManager(self.ecu_config())

    def dlt_logs(self) -> list:
        """DLT-style log records via DID 0xF102 (ITF DLT plugin role)."""
        with DiagnosticClient(
            self.config.host, self.config.diag_port, timeout=5.0
        ) as client:
            return client.read_did_json(0xF102).get("logs", [])

    # -- probe / lifecycle -----------------------------------------
    def probe(self) -> dict:
        """One readiness probe; raises if the ECU is not Running."""
        with DiagnosticClient(
            self.config.host, self.config.diag_port, timeout=2.0
        ) as client:
            client.tester_present()
            state = client.read_did_json(0xF100)
        if state.get("state") != "Running":
            raise RuntimeError(f"ECU state is {state}")
        return state

    def wait_ready(self, timeout: float | None = None) -> dict:
        deadline = time.monotonic() + (
            self.config.wait_timeout if timeout is None else timeout
        )
        last_error: Exception | None = None
        while time.monotonic() < deadline:
            try:
                return self.probe()
            except Exception as exc:  # noqa: BLE001 - retry to deadline
                last_error = exc
            time.sleep(0.5)
        raise RuntimeError(
            f"ECU target {self.config.profile!r} at "
            f"{self.config.host}:{self.config.diag_port} not ready "
            f"within {self.config.wait_timeout}s: {last_error}"
        )

    def bring_up(self) -> "EcuTarget":
        """Start the ECU if this profile owns its lifecycle, then probe.

        Observe-before-act (ITF principle): if the ECU already
        answers, an owned lifecycle is not started again.
        """
        # Wake a sleeping ECU first: valid NM payload.
        try:
            self.nm().send_valid()
        except Exception:  # noqa: BLE001 - probe below decides
            pass
        if self.config.lifecycle != "external":
            try:
                self.probe()
            except Exception:  # noqa: BLE001 - not up yet: start it
                self._start()
                self._brought_up = True
        self.wait_ready()
        return self

    def _start(self) -> None:
        if self.config.lifecycle == "docker-compose":
            subprocess.run(
                [
                    "docker", "compose", "-f",
                    str(REPO_ROOT / "image" / "docker-compose.yml"),
                    "up", "-d",
                ],
                cwd=REPO_ROOT, check=True,
            )
        elif self.config.lifecycle == "local-process":
            env = dict(os.environ)
            env.setdefault("ECU_BIND_HOST", self.config.host)
            env.setdefault("ECU_ADVERTISED_HOST", self.config.host)
            self._process = subprocess.Popen(
                [sys.executable, "-m", "ecu.main"],
                cwd=REPO_ROOT, env=env,
                stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
            )

    def restart(self) -> None:
        """Restart the ECU (only profiles with the lifecycle cap)."""
        if LIFECYCLE not in self.config.capabilities:
            raise CapabilityUnavailable(
                f"target profile {self.config.profile!r} has no "
                "'lifecycle' capability; the framework does not own "
                "this ECU's start/stop"
            )
        self.teardown(force=True)
        self._start()
        self._brought_up = True
        self.wait_ready()

    def teardown(self, force: bool = False) -> None:
        if self.config.keep_target and not force:
            return
        if self.config.lifecycle == "docker-compose" and (
            self._brought_up or force
        ):
            subprocess.run(
                [
                    "docker", "compose", "-f",
                    str(REPO_ROOT / "image" / "docker-compose.yml"),
                    "down", "-v",
                ],
                cwd=REPO_ROOT, check=False,
            )
        elif self.config.lifecycle == "local-process" and self._process:
            self._process.terminate()
            try:
                self._process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait(timeout=10)
            self._process = None
        self._brought_up = False

    def target_logs(self, tail: int = 200) -> str:
        """Best-effort target-side log text for evidence artifacts."""
        if self.config.lifecycle == "docker-compose":
            try:
                out = subprocess.run(
                    [
                        "docker", "compose", "-f",
                        str(REPO_ROOT / "image" / "docker-compose.yml"),
                        "logs", "--tail", str(tail), "ecu",
                    ],
                    cwd=REPO_ROOT, capture_output=True, text=True,
                    timeout=30, check=False,
                )
                return out.stdout + out.stderr
            except Exception as exc:  # noqa: BLE001
                return f"(docker logs unavailable: {exc})"
        return ""
