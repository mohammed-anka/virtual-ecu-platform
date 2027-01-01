"""Framework capture: DLT recording, tcpdump tool."""

import pytest

from framework.base import BaseTestCase

pytestmark = pytest.mark.framework
offline = pytest.mark.offline


class TestTcpdumpResetPingAnnouncement(BaseTestCase):
    def test_tcpdump_reset_ping_announcement(self, tmp_path):
        """Tcpdump + ECUReset 11 01 + ping + vehicle announcement."""
        import socket
        import subprocess
        import threading
        import time

        from framework.packet_capture import record_packet

        # Listen for the unsolicited DoIP vehicle announcement
        # (UDP broadcast on diagnostic-manager start after reset).
        listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind(("", self.config.diagnostic_port))
        except OSError:
            listener.bind(("", 0))
        listener.settimeout(0.5)
        stop = threading.Event()

        def listen():
            while not stop.is_set():
                try:
                    data, addr = listener.recvfrom(4096)
                except (socket.timeout, OSError):
                    continue
                record_packet(
                    "rx", "doip", data, src_host=addr[0],
                    src_port=addr[1], dst_port=self.config.diagnostic_port,
                )

        thread = threading.Thread(target=listen, daemon=True)
        thread.start()
        recorder = self.tcpdump.start(tmp_path / "reset.pcap")
        try:
            result = self.diagnostic_manager.ecu_reset()
            result.validate()  # 51 01, ECU restarts
            # Ping the ECU (ICMP where permitted, else TCP reachability).
            reachable = False
            for _ in range(30):
                ping = subprocess.run(
                    ["ping", "-c", "1", "-W", "1", self.ecu_host],
                    capture_output=True, timeout=5,
                )
                if ping.returncode == 0:
                    reachable = True
                    break
                try:
                    with socket.create_connection(
                        (self.ecu_host, self.config.diagnostic_port),
                        timeout=1.0,
                    ):
                        reachable = True
                        break
                except OSError:
                    time.sleep(0.5)
            assert reachable, "ECU not reachable (ping) after reset"
            # Identification also elicits the announcement response.
            from clients.diagnostic_client import udp_request

            for _ in range(10):
                if udp_request(
                    self.ecu_host, self.config.diagnostic_port, 0x0001,
                    timeout=1.0,
                ):
                    break
                time.sleep(0.5)
            time.sleep(0.5)
        finally:
            packets = recorder.stop()
            stop.set()
            listener.close()
        assert packets, "tcpdump recording is empty"
        # Validate: ECU sent a vehicle announcement (DoIP 0x0004).
        announcements = recorder.filter(
            protocol="doip", contains_hex="03FC0004"
        )
        assert announcements, (
            "no DoIP vehicle announcement (0x0004) in tcpdump "
            f"recording; packets={[p.as_dict() for p in packets]!r}"
        )
        filtered = recorder.export_filtered(
            tmp_path / "announcement.pcap",
            protocol="doip", contains_hex="03FC0004",
        )
        assert filtered.stat().st_size > 24
