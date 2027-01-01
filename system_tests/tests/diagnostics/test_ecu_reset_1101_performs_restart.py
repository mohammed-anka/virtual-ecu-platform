"""UDS diagnostic services over DoIP (ISO 13400-2:2019) / TCP."""

import socket
import struct

import pytest

from framework.base import BaseTestCase

from clients.diagnostic_client import (
    DiagnosticClient,
    DoIpGenericNack,
    DoIpNack,
    NegativeResponse,
    decode_frame,
    discover_vehicle,
    encode_frame,
    parse_vehicle_announcement,
    udp_request,
)

pytestmark = [
    pytest.mark.diagnostics,
    pytest.mark.requires_capability("diagnostics"),
    pytest.mark.test_properties(test_type="integration"),
]


class TestEcuReset1101PerformsRestart(BaseTestCase):
    def test_ecu_reset_1101_performs_restart(self):
        """UDS 11 01: positive response, then a real restart."""
        import time

        before = self.diagnostic_manager.ecu_state()
        result = self.diagnostic_manager.send_uds("11 01")
        assert result.as_dict() == {
            "request": "11 01", "response": "51 01",
        }
        assert result.is_positive_response()
        self.diagnostic_manager.close()

        deadline = time.monotonic() + 15
        after = None
        while time.monotonic() < deadline:
            try:
                state = self.diagnostic_manager.ecu_state()
                if (state.get("state") == "Running"
                        and state.get("boot_count", 0)
                        > before.get("boot_count", 0)):
                    after = state
                    break
            except Exception:  # noqa: BLE001 - ECU restarting
                self.diagnostic_manager.close()
            time.sleep(0.3)
        assert after is not None, (
            f"ECU did not restart: before={before}"
        )
        # Services are back after restart.
        assert self.diagnostic_manager.tester_present().validate()
