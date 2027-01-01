"""AUTOSAR NM3-style Network Manager adaptive application.

The framework (tester) must keep sending a defined valid NM UDP
payload to keep the ECU awake, mirroring AUTOSAR network
management on Ethernet:

- Valid payload (default ``4E 4D 33 01`` = "NM3" + keep-alive):
  ECU stays / becomes awake.  Received while asleep, it wakes the
  ECU (State Manager Sleep -> Startup -> Running).
- Invalid payload, or valid payloads stop: after the configured
  debounce time (default 2 s) without a valid payload, the NM
  requests shutdown from the State Manager; the ECU stops its
  functional applications and enters Sleep.  The bus-sleep timeout
  (default 5 s from the last valid payload) bounds the whole
  transition: the bus is asleep no later than that.
- While asleep only this NM application (and DLT/state/persistency)
  stays up, listening for the valid wake payload.  Diagnostics,
  SOME/IP and SD are down in Sleep, as on a real sleeping ECU.
- A status payload (default ``4E 4D 33 02``) is answered in any
  state with ``4E 4D 33 82 <state-code>`` so a tester can observe
  Awake/ReadySleep/Sleep without waking the ECU; it neither keeps
  the ECU awake nor counts as an invalid payload.

NM states reported: ``Awake`` (valid payloads arriving),
``ReadySleep`` (debounce running / shutting down), ``Sleep``.
"""

from __future__ import annotations

import socket
import threading
import time

from ecu.udp import send_datagram

# ------------------------------------------------------------------
# DEVELOPER: valid NM payloads -- add or change payloads HERE.
#
# Any payload in this list keeps the ECU awake, and receiving one
# while asleep wakes it.  Payloads are hex strings (spaces allowed).
# Mirror changes in the tester list NM_VALID_PAYLOADS in
# system_tests/framework/config.py, and in docs/protocols.md.
# A deployment may instead override the list with
# network_management.valid_payloads in ecu/config/ecu_config.json.
# ------------------------------------------------------------------
VALID_PAYLOADS: list[str] = [
    "4E4D3301",  # "NM3" + keep-alive / wake
    # "4E4D3303",  # example: add another valid payload like this
]
DEFAULT_VALID_PAYLOADS = tuple(VALID_PAYLOADS)
DEFAULT_STATUS_PAYLOAD = "4E4D3302"
STATUS_RESPONSE_PREFIX = bytes.fromhex("4E4D3382")
STATE_CODES = {"Awake": 0x01, "ReadySleep": 0x02, "Sleep": 0x03}


class NetworkManager:
    """NM3 adaptive application; interacts with the State Manager
    through the sleep/wake callbacks wired in ``ecu/main.py``."""

    def __init__(
        self,
        bind_host: str,
        port: int,
        config: dict | None = None,
        dlt=None,
        state_manager=None,
    ) -> None:
        cfg = config or {}
        self._bind_host = bind_host
        self._port = int(port)
        self._dlt = dlt
        self._state_manager = state_manager
        self.enabled = bool(cfg.get("enabled", True))
        self._lock = threading.Lock()
        self._valid_payloads: list[bytes] = []
        self.set_valid_payloads(
            cfg.get("valid_payloads", VALID_PAYLOADS)
        )
        self.status_payload = bytes.fromhex(
            str(cfg.get("status_payload", DEFAULT_STATUS_PAYLOAD))
            .replace(" ", "")
        )
        self.debounce_s = float(cfg.get("debounce_s", 2.0))
        self.bus_sleep_timeout_s = float(
            cfg.get("bus_sleep_timeout_s", 5.0)
        )
        self._on_sleep_request = None
        self._fault_memory = None
        self._on_wake_request = None
        self._socket: socket.socket | None = None
        self._threads: list[threading.Thread] = []
        self._stop_event = threading.Event()
        self._nm_state = "Awake"
        self._last_valid_at: float | None = None
        self._invalid_since: float | None = None
        self._valid_count = 0
        self._invalid_count = 0
        self._sleep_count = 0
        self._wake_count = 0

    # -- wiring ------------------------------------------------------
    def bind_fault_memory(self, fault_memory) -> None:
        self._fault_memory = fault_memory

    def bind_lifecycle_callbacks(self, on_sleep, on_wake) -> None:
        self._on_sleep_request = on_sleep
        self._on_wake_request = on_wake

    # -- valid payload list (developer-editable) ---------------------
    @staticmethod
    def _parse_payload(payload) -> bytes:
        if isinstance(payload, (bytes, bytearray)):
            data = bytes(payload)
        else:
            data = bytes.fromhex(str(payload).replace(" ", ""))
        if not data:
            raise ValueError("NM payload must not be empty")
        return data

    @property
    def valid_payloads(self) -> list[bytes]:
        """Copy of the current valid payload list, in defined order."""
        with self._lock:
            return list(self._valid_payloads)

    def set_valid_payloads(self, payloads) -> None:
        """Replace the valid payload list (hex strings or bytes)."""
        parsed = []
        for payload in payloads:
            data = self._parse_payload(payload)
            if data not in parsed:
                parsed.append(data)
        if not parsed:
            raise ValueError("at least one valid NM payload is required")
        with self._lock:
            self._valid_payloads = parsed

    def add_valid_payload(self, payload) -> None:
        """Add one valid payload at runtime (no-op if present)."""
        data = self._parse_payload(payload)
        with self._lock:
            if data not in self._valid_payloads:
                self._valid_payloads.append(data)

    def remove_valid_payload(self, payload) -> None:
        """Remove one valid payload; the last one cannot be removed."""
        data = self._parse_payload(payload)
        with self._lock:
            if data in self._valid_payloads:
                if len(self._valid_payloads) == 1:
                    raise ValueError(
                        "cannot remove the last valid NM payload"
                    )
                self._valid_payloads.remove(data)

    # -- application lifecycle ---------------------------------------
    def start(self) -> None:
        self._stop_event.clear()
        with self._lock:
            self._nm_state = "Awake"
            # Boot grace: bus-sleep timeout to receive the first
            # valid payload before the ECU may sleep.
            self._last_valid_at = time.monotonic()
            self._invalid_since = None
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._socket.bind((self._bind_host, self._port))
        self._socket.settimeout(0.2)
        for target, name in (
            (self._receive_loop, "nm3-rx"),
            (self._supervise_loop, "nm3-supervise"),
        ):
            thread = threading.Thread(target=target, name=name,
                                      daemon=True)
            thread.start()
            self._threads.append(thread)
        self._log(
            f"NM3 network manager listening on udp/{self._port}, "
            f"debounce {self.debounce_s}s, bus-sleep timeout "
            f"{self.bus_sleep_timeout_s}s, enabled={self.enabled}"
        )

    def stop(self) -> None:
        self._stop_event.set()
        if self._socket:
            self._socket.close()
            self._socket = None
        for thread in self._threads:
            thread.join(timeout=2)
        self._threads.clear()

    # -- status --------------------------------------------------------
    @property
    def nm_state(self) -> str:
        with self._lock:
            return self._nm_state

    def status(self) -> dict:
        with self._lock:
            last = self._last_valid_at
            return {
                "nm_state": self._nm_state,
                "enabled": self.enabled,
                "port": self._port,
                "valid_payloads": [
                    p.hex().upper() for p in self._valid_payloads
                ],
                "debounce_s": self.debounce_s,
                "bus_sleep_timeout_s": self.bus_sleep_timeout_s,
                "seconds_since_valid_payload": (
                    round(time.monotonic() - last, 3)
                    if last is not None else None
                ),
                "valid_payload_count": self._valid_count,
                "invalid_payload_count": self._invalid_count,
                "sleep_count": self._sleep_count,
                "wake_count": self._wake_count,
                "ecu_state": (
                    self._state_manager.state.value
                    if self._state_manager else None
                ),
            }

    # -- receive / supervise -------------------------------------------
    def _receive_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                data, address = self._socket.recvfrom(2048)
            except (TimeoutError, socket.timeout):
                continue
            except OSError:
                return
            self._handle_payload(data, address)

    def _handle_payload(self, data: bytes, address) -> None:
        if data == self.status_payload:
            response = STATUS_RESPONSE_PREFIX + bytes(
                [STATE_CODES[self.nm_state]]
            )
            try:
                send_datagram(self._socket, response, address)
            except OSError:
                pass
            return
        if data in self._valid_payloads:
            wake = False
            with self._lock:
                self._valid_count += 1
                self._last_valid_at = time.monotonic()
                self._invalid_since = None
                if self._nm_state == "Sleep":
                    self._nm_state = "Awake"
                    self._wake_count += 1
                    wake = True
                elif self._nm_state == "ReadySleep":
                    self._nm_state = "Awake"
            if wake:
                self._log("valid NM payload received: waking ECU")
                if self._on_wake_request:
                    threading.Thread(
                        target=self._on_wake_request, daemon=True
                    ).start()
            return
        with self._lock:
            self._invalid_count += 1
            if self._invalid_since is None:
                self._invalid_since = time.monotonic()
        self._log(f"invalid NM payload {data.hex().upper()} ignored")
        if self._fault_memory is not None:
            self._fault_memory.report(
                0xE20001, f"invalid payload {data.hex().upper()}"
            )

    def _supervise_loop(self) -> None:
        while not self._stop_event.wait(0.1):
            if not self.enabled:
                continue
            sleep = False
            with self._lock:
                if self._nm_state == "Sleep":
                    continue
                now = time.monotonic()
                last_valid = self._last_valid_at or now
                since_valid = now - last_valid
                if since_valid >= self.debounce_s:
                    if self._nm_state == "Awake":
                        self._nm_state = "ReadySleep"
                        self._log(
                            "no valid NM payload for "
                            f"{since_valid:.1f}s (debounce "
                            f"{self.debounce_s}s): requesting shutdown"
                        )
                    # Shutdown starts at debounce expiry; the bus
                    # is asleep by the bus-sleep timeout at latest.
                    # Functional shutdown is fast, so sleep follows
                    # immediately unless that would exceed neither.
                    self._nm_state = "Sleep"
                    self._sleep_count += 1
                    sleep = True
            if sleep and self._fault_memory is not None:
                self._fault_memory.report(
                    0xE20002, "keep-alive lost past debounce"
                )
            if sleep and self._on_sleep_request:
                threading.Thread(
                    target=self._on_sleep_request, daemon=True
                ).start()

    def _log(self, message: str) -> None:
        if self._dlt:
            self._dlt.info("NMGR", message)
