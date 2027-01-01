"""Pytest adapter for the virtual ECU system tests (ITF-style).

Modelled on Eclipse S-CORE ITF: tests say what they need
(capabilities, roles) and the target profile decides how the ECU is
reached and who starts/stops it.

    pytest                              # external target (default,
                                        # ECU already running, CI)
    pytest --ecu-target=docker          # framework: compose up/down
    pytest --ecu-target=local           # framework: spawn ECU process
    ECU_HOST=192.168.1.50 pytest --ecu-target=remote
    pytest --ecu-plan                   # print bring-up plan, run nothing
    pytest --ecu-artifacts=full         # evidence + plan + events
    pytest -m diagnostics               # marker subsets (unchanged)

Environment variables keep their historical names and override
profile defaults: ECU_TARGET, ECU_HOST, ECU_DIAG_PORT,
ECU_SOMEIP_PORT, ECU_SD_PORT, ECU_WAIT_TIMEOUT,
ECU_REQUIRE_NATIVE_APPS, ECU_ARTIFACTS, ECU_ARTIFACTS_DIR.

Capability gating: ``@pytest.mark.requires_capability("lifecycle")``
skips a test when the active profile does not offer it (ITF
``@requires_capabilities``); ``--ecu-strict-gating`` turns that into
a collection error.  Traceability: ``@pytest.mark.test_properties(
fully_verifies="...", test_type="...")`` is written into JUnit XML
properties and the evidence report (ITF attribute plugin).

Offline framework tests (``@pytest.mark.offline``) do not need a
running ECU and are exempt from the wait-for-Running fixture.
"""

from __future__ import annotations

import json
import os

import pytest

from framework.evidence import ARTIFACT_LEVELS, EvidenceRecorder, TestRecord
from framework.logs import DltLogCapture
from framework.targets import EcuTarget, resolve_target

# ------------------------------------------------------------------
# Options
# ------------------------------------------------------------------


def pytest_addoption(parser):
    group = parser.getgroup("ecu", "virtual ECU target (ITF-style)")
    group.addoption(
        "--ecu-target", default=None,
        help="target profile: external (default), docker, local, remote",
    )
    group.addoption("--ecu-host", default=None, help="ECU host/IP")
    group.addoption("--ecu-diag-port", type=int, default=None)
    group.addoption("--ecu-someip-port", type=int, default=None)
    group.addoption("--ecu-sd-port", type=int, default=None)
    group.addoption(
        "--ecu-keep-target", action="store_true",
        help="leave an owned target running after the session",
    )
    group.addoption(
        "--ecu-plan", action="store_true",
        help="print the target bring-up plan and run nothing",
    )
    group.addoption(
        "--ecu-strict-gating", action="store_true",
        help="fail collection instead of skipping when a test "
        "requires a capability the target does not offer",
    )
    group.addoption(
        "--ecu-artifacts", default=None, choices=ARTIFACT_LEVELS,
        help="evidence level: none, standard (default), full",
    )
    group.addoption(
        "--ecu-artifacts-dir", default=None,
        help="evidence run directory (default: itf-run/)",
    )


def _config_from_pytest(config):
    return resolve_target(
        config.getoption("--ecu-target"),
        host=config.getoption("--ecu-host"),
        diag_port=config.getoption("--ecu-diag-port"),
        someip_port=config.getoption("--ecu-someip-port"),
        sd_port=config.getoption("--ecu-sd-port"),
        keep_target=config.getoption("--ecu-keep-target"),
    )


def pytest_configure(config):
    config._ecu_target_config = _config_from_pytest(config)
    level = (
        config.getoption("--ecu-artifacts")
        or os.environ.get("ECU_ARTIFACTS")
        or "standard"
    )
    config._ecu_evidence = EvidenceRecorder(
        plan=config._ecu_target_config.plan(), level=level
    )
    if config.getoption("--ecu-plan"):
        print(json.dumps(config._ecu_target_config.plan(), indent=2))
        pytest.exit("ecu plan printed; no tests run", returncode=0)


# ------------------------------------------------------------------
# Collection: capability gating + offline exemption
# ------------------------------------------------------------------


def _required_capabilities(item) -> list:
    required = []
    for mark in item.iter_markers("requires_capability"):
        required.extend(mark.args)
    return required


def pytest_collection_modifyitems(config, items):
    target_config = config._ecu_target_config
    strict = config.getoption("--ecu-strict-gating")
    for item in items:
        missing = target_config.missing_capabilities(
            _required_capabilities(item)
        )
        if missing:
            reason = (
                f"target profile {target_config.profile!r} does not "
                f"offer capabilities {list(missing)}"
            )
            if strict:
                raise pytest.UsageError(
                    f"{item.nodeid}: {reason} (--ecu-strict-gating)"
                )
            item.add_marker(pytest.mark.skip(reason=reason))
        if "offline" not in item.keywords:
            item.fixturenames.append("ecu_ready")


# ------------------------------------------------------------------
# Fixtures: target + roles (back-compatible names kept)
# ------------------------------------------------------------------


@pytest.fixture(scope="session")
def target_config(request):
    return request.config._ecu_target_config


@pytest.fixture(scope="session")
def ecu_config(target_config):
    """Manager configuration (SSH/diag/NM) for the current ECU."""
    return EcuTarget(target_config).ecu_config()


@pytest.fixture(scope="session")
def nm_manager(ecu_config):
    """NM3 manager; its keep-alive keeps the ECU awake all session.

    The framework must always send the valid NM payload, otherwise
    the ECU sleeps after the debounce time.  NM tests stop/start
    this same keep-alive to verify sleep and wake.
    """
    from framework.nm_manager import NmManager

    manager = NmManager(ecu_config)
    manager.start_keepalive()
    yield manager
    manager.close()


@pytest.fixture(scope="session")
def target(target_config, nm_manager):
    """The live ECU target: bring-up, probe, teardown (ITF target)."""
    ecu_target = EcuTarget(target_config).bring_up()
    yield ecu_target
    ecu_target.teardown()


@pytest.fixture(scope="session")
def ecu_host(target_config) -> str:
    return target_config.host


@pytest.fixture(scope="session")
def diag_port(target_config) -> int:
    return target_config.diag_port


@pytest.fixture(scope="session")
def someip_port(target_config) -> int:
    return target_config.someip_port


@pytest.fixture(scope="session")
def sd_port(target_config) -> int:
    return target_config.sd_port


@pytest.fixture(scope="session")
def ecu_ready(target) -> None:
    """ECU answers TesterPresent and reports Running (via target)."""
    # bring_up() already probed; keep the named fixture for compat.
    return None


@pytest.fixture()
def diag(target):
    client = target.diag()
    yield client
    client.close()


@pytest.fixture()
def someip(target):
    client = target.someip()
    yield client
    client.close()


@pytest.fixture()
def sd(target):
    client = target.sd()
    yield client
    client.close()


@pytest.fixture()
def diagnostic_manager(target):
    """DiagnosticManager API: send UDS, validated response."""
    manager = target.diagnostics()
    yield manager
    manager.close()


@pytest.fixture()
def ssh_manager(target):
    """SshManager API (Paramiko, key-only root)."""
    manager = target.ssh()
    yield manager
    manager.close()


@pytest.fixture()
def dlt_capture(target):
    """DLT log capture around one test (ITF DLT plugin role)."""
    capture = DltLogCapture(target).start()
    yield capture
    capture.stop()


@pytest.fixture()
def native_cpu_burnout(diag, target_config):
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
        if target_config.require_native_apps:
            pytest.fail(problem)
        pytest.skip(problem)
    return app


# ------------------------------------------------------------------
# Traceability properties + evidence
# ------------------------------------------------------------------


def _traceability_properties(item) -> dict:
    properties = {}
    for mark in item.iter_markers("test_properties"):
        properties.update(mark.kwargs)
    target_config = item.config._ecu_target_config
    properties.setdefault("ecu_target_profile", target_config.profile)
    properties.setdefault("ecu_host", target_config.host)
    return properties


def pytest_runtest_setup(item):
    # JUnit XML properties (ITF attribute-plugin equivalent); must
    # be on the item before the test runs for junitxml to pick up.
    for key, value in _traceability_properties(item).items():
        if not any(k == key for k, _ in item.user_properties):
            item.user_properties.append((key, str(value)))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if report.when != "call" and not (
        report.when == "setup" and report.skipped
    ):
        return
    properties = _traceability_properties(item)
    item.config._ecu_evidence.record(
        TestRecord(
            nodeid=item.nodeid,
            outcome=report.outcome,
            duration_s=getattr(report, "duration", 0.0),
            markers=sorted(
                m.name for m in item.iter_markers()
                if m.name not in ("parametrize",)
            ),
            capabilities=_required_capabilities(item),
            properties=properties,
            message=str(report.longrepr)[:500]
            if report.failed else "",
        )
    )


def pytest_sessionfinish(session, exitstatus):
    config = session.config
    recorder = getattr(config, "_ecu_evidence", None)
    if (
        recorder is None
        or recorder.level == "none"
        or config.option.collectonly
    ):
        return
    directory = (
        config.getoption("--ecu-artifacts-dir")
        or os.environ.get("ECU_ARTIFACTS_DIR")
        or "itf-run"
    )
    written = recorder.write(directory)
    config._ecu_evidence_paths = [str(p) for p in written]


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    target_config = getattr(config, "_ecu_target_config", None)
    if target_config is not None:
        terminalreporter.write_line(
            f"ecu target: {target_config.profile} "
            f"({target_config.host}, lifecycle="
            f"{target_config.lifecycle}, capabilities="
            f"{sorted(target_config.capabilities)})"
        )
    for path in getattr(config, "_ecu_evidence_paths", []):
        terminalreporter.write_line(f"ecu evidence: {path}")
