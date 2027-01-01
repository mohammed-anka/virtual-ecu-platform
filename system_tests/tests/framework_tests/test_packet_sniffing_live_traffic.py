"""Framework capture: DLT streaming/filtering, packet sniffing."""

import pytest

from framework.base import BaseTestCase

pytestmark = pytest.mark.framework
offline = pytest.mark.offline


class TestPacketSniffingLiveTraffic(BaseTestCase):
    def test_packet_sniffing_live_traffic(self, tmp_path):
        capture = self.packet_capture.start()
        self.diagnostic_manager.read_dtcs()
        self.someip.get_speed_kmh()
        self.nm_manager.send_valid()
        doip = capture.assert_seen(protocol="doip", uds_sid=0x19)
        assert doip.direction == "tx"
        assert capture.query(protocol="doip", direction="rx")
        assert capture.query(
            protocol="someip", someip_service=0x1234
        )
        assert capture.query(protocol="nm", contains_hex="4E4D3301")
        pcap = capture.export_pcap(tmp_path / "live.pcap")
        assert pcap.stat().st_size > 24
