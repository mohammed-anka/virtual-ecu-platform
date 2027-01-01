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

Tests use ONE main fixture, ``ecu``, and take everything from it::

    def test_example(ecu):
        assert ecu.nm_manager.keepalive_running
        ecu.diagnostic_manager.send_uds("3E 00").validate()
        ecu.diag.tester_present()
        ecu.ssh_manager.execute("whoami")
        ecu.config.ecu_ip, ecu.ecu_host, ecu.diag_port

Per-test clients/managers (diag, someip, sd, diagnostic_manager,
ssh_manager, dlt_capture) are created lazily on first access and
closed after the test; nm_manager/config/target are session-wide.
"""

from __future__ import annotations

import json
import os

import pytest

from framework.evidence import ARTIFACT_LEVELS, EvidenceRecorder, TestRecord
from framework.logs import DltLogCapture, DltStreamCapture
from framework.packet_capture import SNIFFER, PacketCapture
from framework.recording import ExecutionRecorder
from framework.output import TestOutputRecorder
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
        "--ecu-output-dir", default=None,
        help="output folder for execution.log, junit.xml and "
        "test_cases_data/ (default: output/)",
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
    output_dir = (
        config.getoption("--ecu-output-dir")
        or os.environ.get("ECU_OUTPUT_DIR")
        or "output"
    )
    config._ecu_output = TestOutputRecorder(output_dir)
    if not config.getoption("--ecu-plan") and not config.option.collectonly:
        config._ecu_output.start(
            f"target={config._ecu_target_config.profile} "
            f"host={config._ecu_target_config.host}"
        )
        # JUnit XML results in the output folder by default;
        # an explicit --junitxml still wins.
        # NM3 keep-alive is owned by the framework (not CI): start
        # sending the valid payload as soon as the framework loads,
        # so a sleeping ECU wakes and stays awake; tests control it
        # via self.nm_manager.stop_keepalive()/start_keepalive().
        from framework.config import EcuConfig
        from framework.nm_manager import NmManager

        nm_config = EcuConfig.from_env(
            ecu_ip=config._ecu_target_config.host
        )
        config._ecu_nm_manager = NmManager(nm_config)
        config._ecu_nm_manager.start_keepalive()
        # Whole-execution DLT + tcpdump recording into output/.
        config._ecu_recorder = ExecutionRecorder(
            config._ecu_target_config.host, 3490, output_dir
        ).start()
        if not getattr(config.option, "xmlpath", None):
            config.option.xmlpath = str(
                config._ecu_output.junit_xml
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
        # Tests are classes extending BaseTestCase and take every
        # API from self.<name> (pytest built-ins are exempt).
        from framework.base import BaseTestCase

        cls = getattr(item, "cls", None)
        if cls is None or not issubclass(cls, BaseTestCase):
            raise pytest.UsageError(
                f"{item.nodeid}: test cases must be methods of a "
                "class extending framework.base.BaseTestCase"
            )
        allowed = {"tmp_path", "capsys", "capsysbinary", "capfd",
                   "monkeypatch", "request"}
        used = set(getattr(item._fixtureinfo, "argnames", []))
        extra = used - allowed
        if extra:
            raise pytest.UsageError(
                f"{item.nodeid}: tests must use self.<name> APIs "
                f"from BaseTestCase, not fixtures {sorted(extra)}"
            )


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
def nm_manager(request, ecu_config):
    """NM3 manager; its keep-alive keeps the ECU awake all session.

    The framework must always send the valid NM payload, otherwise
    the ECU sleeps after the debounce time.  NM tests stop/start
    this same keep-alive to verify sleep and wake.
    """
    from framework.nm_manager import NmManager

    manager = getattr(request.config, "_ecu_nm_manager", None)
    if manager is None:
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


class EcuTestContext:
    """Everything a test needs, yielded by the main ``ecu`` fixture.

    Session-wide values are plain attributes; per-test clients and
    managers are created lazily on first access (fresh session /
    security state per test) and closed by ``close()``.
    """

    def __init__(self, target, target_config, ecu_config, nm_manager):
        self.target = target
        self.target_config = target_config
        self.config = ecu_config
        self.ecu_config = ecu_config
        self.nm_manager = nm_manager
        self.ecu_host = target_config.host
        self.diag_port = target_config.diag_port
        self.someip_port = target_config.someip_port
        self.sd_port = target_config.sd_port
        self._created = {}

    def _lazy(self, name, factory):
        if name not in self._created:
            self._created[name] = factory()
        return self._created[name]

    @property
    def diag(self):
        """Connected DiagnosticClient (fresh per test)."""
        return self._lazy("diag", self.target.diag)

    @property
    def someip(self):
        """SomeIpClient for VehicleService method calls."""
        return self._lazy("someip", self.target.someip)

    @property
    def sd(self):
        """SdClient for discovery/subscription + notifications."""
        return self._lazy("sd", self.target.sd)

    @property
    def diagnostic_manager(self):
        """DiagnosticManager API: send UDS, validated response."""
        return self._lazy("diagnostic_manager",
                          self.target.diagnostics)

    @property
    def ssh_manager(self):
        """SshManager API (Paramiko, key-only root).

        Created directly from config (no connection until execute);
        SSH tests themselves are capability-gated by marker.
        """
        from framework.ssh_manager import SshManager

        return self._lazy(
            "ssh_manager", lambda: SshManager(self.config)
        )

    @property
    def dlt_capture(self):
        """DLT log capture started on first access (ITF DLT role)."""
        return self._lazy(
            "dlt_capture",
            lambda: DltLogCapture(self.target).start(),
        )

    @property
    def dlt_stream(self):
        """Live DLT streaming capture (filter on start())."""
        return self._lazy(
            "dlt_stream",
            lambda: DltStreamCapture(
                self.config.ecu_ip, self.config.dlt_port
            ),
        )

    @property
    def packet_capture(self):
        """Packet sniffing/filtering capture (start() to begin)."""
        return self._lazy("packet_capture", PacketCapture)

    @property
    def dlt_recorder(self):
        """DLT recorder API (BMW python-dlt based, .dlt files)."""
        from framework.dlt_recorder import DltRecorder

        return self._lazy(
            "dlt_recorder",
            lambda: DltRecorder(
                self.config.ecu_ip, self.config.dlt_port
            ),
        )

    @property
    def tcpdump(self):
        """Tcpdump recording tool (start/stop/filter)."""
        from framework.tcpdump import TcpdumpRecorder

        return self._lazy(
            "tcpdump", lambda: TcpdumpRecorder(self.config.ecu_ip)
        )

    @property
    def native_cpu_burnout(self):
        """cpu_burnout app info from DID 0xF104.

        Locally (no Docker image / native build) the app may be
        absent: skip with instructions. In CI
        ECU_REQUIRE_NATIVE_APPS=1 turns absence or an incompatible
        target into a hard failure, so the native path can never
        silently stop being tested.
        """
        if "native_cpu_burnout" not in self._created:
            status = self.diag.native_apps()
            app = next(
                (a for a in status["apps"]
                 if a["name"] == "cpu_burnout"), None
            )
            problem = None
            if app is None:
                problem = (
                    "cpu_burnout not installed on the ECU "
                    f"(apps_dir={status.get('apps_dir')!r}); build "
                    "it with `cmake --preset linux-x86_64` in "
                    "native_apps/, install to dist/, and start "
                    "the ECU with ECU_NATIVE_APPS_DIR="
                    "native_apps/build/linux-x86_64/dist "
                    "(see docs/getting-started.md)"
                )
            elif not app["compatible"]:
                problem = (
                    f"cpu_burnout built for {app['built_target']} "
                    f"but ECU platform is {status['platform']}"
                )
            if problem:
                if self.target_config.require_native_apps:
                    pytest.fail(problem)
                pytest.skip(problem)
            self._created["native_cpu_burnout"] = app
        return self._created["native_cpu_burnout"]

    def close(self):
        for name, obj in reversed(list(self._created.items())):
            if name in ("dlt_capture", "dlt_stream"):
                obj.stop()
            elif name in ("dlt_recorder", "tcpdump"):
                try:
                    obj.stop()
                except Exception:  # noqa: BLE001
                    pass
            elif hasattr(obj, "close"):
                obj.close()
        self._created.clear()


@pytest.fixture()
def ecu(target, target_config, ecu_config, nm_manager):
    """Main fixture: the only fixture tests use.

    Yields an EcuTestContext with nm_manager, diagnostic_manager,
    ssh_manager, diag, someip, sd, dlt_capture, native_cpu_burnout,
    config/ecu_config, target, target_config, ecu_host and ports::

        def test_example(ecu):
            assert ecu.nm_manager.keepalive_running
    """
    context = EcuTestContext(
        target, target_config, ecu_config, nm_manager
    )
    yield context
    context.close()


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
    item._ecu_packet_marker = SNIFFER.marker()
    recorder = getattr(item.config, "_ecu_recorder", None)
    item._ecu_dlt_marker = recorder.dlt_marker() if recorder else 0
    # JUnit XML properties (ITF attribute-plugin equivalent); must
    # be on the item before the test runs for junitxml to pick up.
    for key, value in _traceability_properties(item).items():
        if not any(k == key for k, _ in item.user_properties):
            item.user_properties.append((key, str(value)))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    recorder = getattr(item.config, "_ecu_output", None)
    if recorder is not None:
        recorder.record_report(report)
        if report.when == "teardown":
            # Per-test packet sniffing dump for failure analysis.
            try:
                test_dir = recorder.test_case_dir(item.nodeid)
                execution = getattr(
                    item.config, "_ecu_recorder", None
                )
                if execution is not None:
                    execution.write_test_slice(
                        test_dir,
                        getattr(item, "_ecu_dlt_marker", 0),
                        getattr(item, "_ecu_packet_marker", 0),
                    )
            except Exception:  # noqa: BLE001 - never fail a test
                pass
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
    recorder = getattr(config, "_ecu_output", None)
    if recorder is not None and not config.option.collectonly:
        stats = {}
        reporter = config.pluginmanager.get_plugin("terminalreporter")
        if reporter is not None:
            stats = {
                key: len(value)
                for key, value in reporter.stats.items()
            }
        total = getattr(session, "testscollected", 0)
        recorder.finish(
            f"exitstatus={exitstatus} total={total} "
            f"passed={stats.get('passed', 0)} "
            f"failed={stats.get('failed', 0)} "
            f"errors={stats.get('error', 0)} "
            f"skipped={stats.get('skipped', 0)}"
        )
    execution = getattr(config, "_ecu_recorder", None)
    if execution is not None and not config.option.collectonly:
        execution.finish()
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
