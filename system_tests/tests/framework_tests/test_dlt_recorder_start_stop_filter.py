"""Framework capture: DLT recording, tcpdump tool."""

import pytest

from framework.base import BaseTestCase

pytestmark = pytest.mark.framework
offline = pytest.mark.offline


class TestDltRecorderStartStopFilter(BaseTestCase):
    def test_dlt_recorder_start_stop_filter(self, tmp_path):
        recorder = self.dlt_recorder.start(
            tmp_path / "recording.dlt", context="DEM"
        )
        try:
            dm = self.diagnostic_manager
            dm.clear_dtcs()
            dm.set_session(0x03)
            dm.send_uds([0x27, 0x01]).validate()
            dm.send_uds([0x27, 0x02, 0, 0, 0, 0])  # wrong key -> DTC
            record = recorder.wait_for("DTC", timeout_s=5.0)
            assert record["context"] == "DEM"
        finally:
            records = recorder.stop()
            self.diagnostic_manager.clear_dtcs()
        assert records and all(r["context"] == "DEM" for r in records)
        assert recorder.query(contains="DTC")
        assert (tmp_path / "recording.dlt").stat().st_size > 0
