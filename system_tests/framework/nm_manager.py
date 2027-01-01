"""NM3 network-management manager (tester side).

The framework keeps the ECU awake by sending the defined valid NM
UDP payload periodically.  Stop sending it (or send an invalid
payload instead) and, after the debounce time (2 s), the ECU
shuts down into Sleep (bus asleep within the 5 s bus-sleep
timeout); send the valid payload again to wake it.

    nm = NmManager(config)
    nm.start_keepalive()      # valid payload every 0.5 s
    nm.status()               # "Awake" / "ReadySleep" / "Sleep"
    nm.stop_keepalive()       # ECU will sleep after debounce
    nm.send_valid()           # wake it again
"""

from __future__ import annotations

import socket
import threading
import time

from clients.someip_client import send_datagram
from framework.config import EcuConfig
from framework.packet_capture import record_packet as _record

STATE_NAMES = {0x01: "Awake", 0x02: "ReadySleep", 0x03: "Sleep"}
INVALID_PAYLOAD = bytes.fromhex("4E4D33FF")


class NmManager:
    def __init__(self, config: EcuConfig | None = None) -> None:
        self.config = config or EcuConfig.from_env()
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.settimeout(2.0)
        self._keepalive_stop = threading.Event()
        self._keepalive_thread: threading.Thread | None = None
        self._lock = threading.Lock()

    @property
    def _address(self):
        return (self.config.ecu_ip, self.config.nm_port)

    @property
    def valid_payloads(self) -> list[bytes]:
        """Valid NM payload list (mirror of the ECU list)."""
        return list(self.config.nm_valid_payloads)

    def send_valid(self, payload: bytes | None = None) -> None:
        """Send a valid payload (default: first in the list)."""
        data = payload or self.config.nm_valid_payload
        with self._lock:
            send_datagram(self._socket, data, self._address, protocol="nm")

    def send_invalid(self, payload: bytes = INVALID_PAYLOAD) -> None:
        with self._lock:
            send_datagram(self._socket, payload, self._address, protocol="nm")

    def send_payload(self, payload: bytes) -> None:
        with self._lock:
            send_datagram(self._socket, payload, self._address, protocol="nm")

    def status(self, timeout: float = 2.0) -> str:
        """NM state without waking: Awake / ReadySleep / Sleep."""
        with self._lock:
            self._socket.settimeout(timeout)
            send_datagram(
                self._socket, self.config.nm_status_payload,
                self._address,
            )
            data, _ = self._socket.recvfrom(64)
            _record("rx", "nm", data, src_host=self.config.ecu_ip,
                    src_port=self.config.nm_port)
        if len(data) >= 5 and data[:4] == bytes.fromhex("4E4D3382"):
            return STATE_NAMES.get(data[4], f"Unknown({data[4]})")
        raise RuntimeError(f"unexpected NM status response {data.hex()}")

    def wait_for_state(self, state: str,
                       timeout: float = 10.0) -> str:
        deadline = time.monotonic() + timeout
        last = None
        while time.monotonic() < deadline:
            try:
                last = self.status(timeout=1.0)
            except OSError:
                last = None
            if last == state:
                return last
            time.sleep(0.2)
        raise RuntimeError(
            f"NM state did not become {state} within {timeout}s "
            f"(last: {last})"
        )

    # Keep-alive ------------------------------------------------------
    def start_keepalive(self, interval_s: float = 0.5) -> None:
        if self._keepalive_thread and self._keepalive_thread.is_alive():
            return
        self._keepalive_stop.clear()

        def _loop():
            while not self._keepalive_stop.is_set():
                try:
                    self.send_valid()
                except OSError:
                    pass
                self._keepalive_stop.wait(interval_s)

        self._keepalive_thread = threading.Thread(
            target=_loop, name="nm3-keepalive", daemon=True
        )
        self._keepalive_thread.start()

    def stop_keepalive(self) -> None:
        self._keepalive_stop.set()
        if self._keepalive_thread:
            self._keepalive_thread.join(timeout=2)
            self._keepalive_thread = None

    @property
    def keepalive_running(self) -> bool:
        return bool(
            self._keepalive_thread
            and self._keepalive_thread.is_alive()
        )

    def close(self) -> None:
        self.stop_keepalive()
        self._socket.close()
