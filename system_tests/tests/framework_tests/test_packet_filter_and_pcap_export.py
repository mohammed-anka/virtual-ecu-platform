"""Framework capture: DLT streaming/filtering, packet sniffing."""

import pytest

from framework.base import BaseTestCase

pytestmark = pytest.mark.framework
offline = pytest.mark.offline


class TestPacketFilterAndPcapExport(BaseTestCase):
    @offline
    def test_packet_filter_and_pcap_export(self, tmp_path):
        from framework.packet_capture import (
            PacketCapture, record_packet,
        )

        capture = PacketCapture().start()
        record_packet(
            "tx", "doip",
            bytes.fromhex("03FC80010000000C0E8000011902FF"),
            dst_host="172.28.0.10", dst_port=13400, transport="tcp",
        )
        record_packet(
            "tx", "someip",
            bytes.fromhex("12340001000000080001000101000000"),
            dst_host="172.28.0.10", dst_port=30501,
        )
        record_packet(
            "tx", "nm", bytes.fromhex("4E4D3301"),
            dst_host="172.28.0.10", dst_port=30502,
        )
        assert capture.query(protocol="doip", uds_sid=0x19)
        assert capture.query(
            protocol="someip", someip_service=0x1234,
            someip_method=0x0001,
        )
        assert capture.query(contains_hex="4E4D3301")
        assert capture.query(port=30502)[0].protocol == "nm"
        pcap = capture.export_pcap(tmp_path / "capture.pcap")
        assert pcap.read_bytes()[:4] == bytes.fromhex("D4C3B2A1")
        jsonl = capture.export_jsonl(tmp_path / "capture.jsonl")
        assert len(jsonl.read_text().splitlines()) == 3
