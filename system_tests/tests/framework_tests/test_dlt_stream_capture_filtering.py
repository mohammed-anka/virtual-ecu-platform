"""Framework capture: DLT streaming/filtering, packet sniffing."""

import pytest

from framework.base import BaseTestCase

pytestmark = pytest.mark.framework
offline = pytest.mark.offline


class TestDltStreamCaptureFiltering(BaseTestCase):
    def test_dlt_stream_capture_filtering(self):
        capture = self.dlt_stream.start(
            contexts=("DEM", "DIAG"), max_level="ERROR"
        )
        try:
            dm = self.diagnostic_manager
            dm.clear_dtcs()
            dm.set_session(0x03)
            dm.send_uds([0x27, 0x01]).validate()
            dm.send_uds([0x27, 0x02, 0, 0, 0, 0])  # wrong key -> DTC
            record = capture.wait_for("DTC", timeout_s=5.0)
            assert record["context"] == "DEM"
            assert record["level"] == "ERROR"
            assert all(
                r["level"] in ("FATAL", "ERROR")
                for r in capture.captured
            )
        finally:
            capture.stop()
            self.diagnostic_manager.clear_dtcs()
