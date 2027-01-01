"""Base test case + API wrapper for ECU system tests.

Test cases are classes extending :class:`BaseTestCase`.  All
framework APIs live on :class:`EcuApiWrapper`, which the base class
extends, so a test calls them directly through ``self`` -- no
fixture parameters, no manager imports in the test file::

    from framework.base import BaseTestCase


    class TestNetworkManagement(BaseTestCase):
        def setup(self):
            # optional, runs before each test method
            ...

        def test_keepalive(self):
            assert self.nm_manager.keepalive_running
            self.diagnostic_manager.send_uds("3E 00").validate()
            self.ssh_manager.execute("whoami")

        def teardown(self):
            # optional, runs after each test method (also on failure)
            ...

Execution order per test method: ``setup()`` -> test -> 
``teardown()``.  The main ``ecu`` fixture (conftest) is bound
automatically before ``setup()``; offline tests
(``@pytest.mark.offline``) run without an ECU and must not touch
the wrapper APIs.
"""

from __future__ import annotations

import logging

import pytest

logger = logging.getLogger("ecu.test")


class EcuApiWrapper:
    """All tester APIs, exposed as ``self.<api>`` on test cases.

    Delegates to the main ``ecu`` fixture context bound by
    :class:`BaseTestCase`; per-test clients/managers are created
    lazily by that context and closed after the test.
    """

    _ecu_context = None

    def _bind_ecu(self, context) -> None:
        self._ecu_context = context

    @property
    def ecu(self):
        """The bound main-fixture context (EcuTestContext)."""
        if self._ecu_context is None:
            raise RuntimeError(
                "ECU APIs are not bound: offline tests run without "
                "an ECU; remove @pytest.mark.offline to use them"
            )
        return self._ecu_context

    # -- managers ------------------------------------------------------
    @property
    def nm_manager(self):
        """NM3 manager; keep-alive keeps the ECU awake."""
        return self.ecu.nm_manager

    @property
    def diagnostic_manager(self):
        """DiagnosticManager UDS API (fresh per test)."""
        return self.ecu.diagnostic_manager

    @property
    def ssh_manager(self):
        """Paramiko SshManager, key-only root."""
        return self.ecu.ssh_manager

    # -- protocol clients ----------------------------------------------
    @property
    def diag(self):
        """DiagnosticClient (fresh session/security per test)."""
        return self.ecu.diag

    @property
    def someip(self):
        """SomeIpClient for VehicleService method calls."""
        return self.ecu.someip

    @property
    def sd(self):
        """SdClient for discovery/subscription + notifications."""
        return self.ecu.sd

    @property
    def dlt_capture(self):
        """DLT log capture (snapshot/diff), started on first access."""
        return self.ecu.dlt_capture

    @property
    def dlt_stream(self):
        """Live DLT streaming capture with filtering (TCP 3490).

        ``capture = self.dlt_stream.start(context="DEM",
        max_level="WARN")`` then ``capture.wait_for("DTC")`` /
        ``capture.stop()`` / ``capture.query(...)``.
        """
        return self.ecu.dlt_stream

    @property
    def dlt_recorder(self):
        """DLT recorder (BMW python-dlt API): start/stop/filter.

        ``rec = self.dlt_recorder.start("x.dlt", context="DEM")``,
        ``rec.wait_for("DTC")``, ``records = rec.stop()``,
        ``rec.query(contains="DTC")``.
        """
        return self.ecu.dlt_recorder

    @property
    def tcpdump(self):
        """Tcpdump tool: start/stop recording, then filter pcap.

        ``rec = self.tcpdump.start("x.pcap")``, ``rec.stop()``,
        ``rec.filter(protocol="doip")``, ``rec.assert_seen(...)``.
        """
        return self.ecu.tcpdump

    @property
    def packet_capture(self):
        """Packet sniffing + filtering over all framework traffic.

        ``capture = self.packet_capture.start()`` then
        ``capture.query(protocol="doip", uds_sid=0x19)``,
        ``capture.assert_seen(protocol="someip",
        someip_service=0x1234)``, ``capture.export_pcap(path)``.
        """
        return self.ecu.packet_capture

    @property
    def native_cpu_burnout(self):
        """cpu_burnout app info from DID 0xF104 (skip/fail rules)."""
        return self.ecu.native_cpu_burnout

    # -- configuration / target -----------------------------------------
    @property
    def config(self):
        """EcuConfig (SSH/diag/NM configuration)."""
        return self.ecu.config

    @property
    def ecu_config(self):
        return self.ecu.ecu_config

    @property
    def target(self):
        """Live EcuTarget (bring-up/probe/roles)."""
        return self.ecu.target

    @property
    def target_config(self):
        """Resolved target profile."""
        return self.ecu.target_config

    @property
    def ecu_host(self) -> str:
        return self.ecu.ecu_host

    @property
    def diag_port(self) -> int:
        return self.ecu.diag_port

    @property
    def someip_port(self) -> int:
        return self.ecu.someip_port

    @property
    def sd_port(self) -> int:
        return self.ecu.sd_port

    def ping_ecu(self, timeout_s: float = 1.0) -> bool:
        """ECU application ping: DoIP vehicle identification request.

        True when the ECU answers (awake); False when asleep or
        unreachable.  (ICMP still answers in Sleep because the
        container/host OS stays up.)
        """
        from clients.diagnostic_client import udp_request

        return udp_request(
            self.ecu_host, self.config.diagnostic_port, 0x0001,
            timeout=timeout_s,
        ) is not None

    # -- convenience API shortcuts ---------------------------------------
    def send_uds(self, request):
        """Send UDS via DiagnosticManager; returns the response."""
        return self.diagnostic_manager.send_uds(request)

    def ssh_execute(self, command: str):
        """Execute a shell command on the ECU over SSH."""
        return self.ssh_manager.execute(command)

    def nm_status(self) -> str:
        """NM state without waking: Awake/ReadySleep/Sleep."""
        return self.nm_manager.status()

    @property
    def log(self) -> logging.Logger:
        """Logger writing to execution.log + per-test log."""
        return logger


class BaseTestCase(EcuApiWrapper):
    """Base class for every ECU test case class.

    Override ``setup()``/``teardown()`` per test class if needed;
    both default to no-ops.  ``setup()`` runs first, then the test
    method, then ``teardown()`` -- teardown runs even when setup
    or the test fails.
    """

    def setup(self) -> None:
        """Runs before each test method (override if needed)."""

    def teardown(self) -> None:
        """Runs after each test method (override if needed)."""

    @pytest.fixture(autouse=True)
    def _ecu_base_fixture(self, request):
        if "offline" not in request.node.keywords:
            self._bind_ecu(request.getfixturevalue("ecu"))
        logger.info("setup %s", request.node.nodeid)
        try:
            self.setup()
            yield
        finally:
            logger.info("teardown %s", request.node.nodeid)
            self.teardown()
            self._ecu_context = None
