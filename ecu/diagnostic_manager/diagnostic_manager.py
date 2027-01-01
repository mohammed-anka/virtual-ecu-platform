"""Diagnostic Manager: UDS (ISO 14229) over DoIP (ISO 13400-2:2019).

DoIP entity on port 13400, UDP + TCP, protocol version 0x03
(ISO 13400-2:2019; 0x01 = 2010, 0x02 = 2012), inverse byte 0xFC.
Vehicle identification requests may also use version 0xFF, as the
standard allows for testers that do not know the entity version yet.

Implemented payload types:

    0x0000  generic DoIP header NACK
    0x0001  vehicle identification request            (UDP)
    0x0002  vehicle identification request with EID   (UDP)
    0x0003  vehicle identification request with VIN   (UDP)
    0x0004  vehicle announcement / identification response (UDP,
            also sent unsolicited on startup, best effort)
    0x0005  routing activation request                (TCP)
    0x0006  routing activation response               (TCP)
    0x0007  alive check request                       (TCP)
    0x0008  alive check response                      (TCP)
    0x4001  DoIP entity status request                (UDP + TCP)
    0x4002  DoIP entity status response
    0x4003  diagnostic power mode information request (UDP + TCP)
    0x4004  diagnostic power mode information response
    0x8001  diagnostic message: source addr + target addr + UDS (TCP)
    0x8002  diagnostic message positive ACK (sent before the UDS
            response on the same connection)
    0x8003  diagnostic message negative ACK

Diagnostic messages are only accepted after successful routing
activation on that TCP connection, addressed from the activated
tester logical address to this ECU's logical address. Logical
addresses, EID/GID and announcement settings come from the
``diagnostics`` config section (see docs/protocols.md).

UDS services (ISO 14229 subset, unchanged):

    0x10 DiagnosticSessionControl   0x01 default / 0x02 programming /
                                    0x03 extended
    0x11 ECUReset                   0x01 hard reset: functional apps
                                    restart, boot count increments
    0x22 ReadDataByIdentifier       VIN, versions, ECU state, app list,
                                    recent DLT logs, health status
    0x27 SecurityAccess             seed/key (level 0x01/0x02)
    0x31 RoutineControl             0xFF01 restart application by name
                                    0xFF10 native test app start/stop/
                                    results (subfunctions 01/02/03,
                                    JSON parameters; both routines
                                    need extended session + unlock)
    0x3E TesterPresent

Negative responses use 0x7F <SID> <NRC> with standard NRC values.
"""

from __future__ import annotations

import json
import secrets
import socket
import struct
import threading

from ecu.udp import send_datagram

DOIP_HEADER = struct.Struct(">BBHI")
# ISO 13400-2:2019 is DoIP protocol version 0x03 (0x01 = 2010, 0x02 = 2012).
DOIP_PROTOCOL_VERSION = 0x03
# Testers may send vehicle identification requests with version 0xFF.
DOIP_VERSION_IDENTIFICATION = 0xFF

PT_GENERIC_NACK = 0x0000
PT_VEHICLE_ID_REQUEST = 0x0001
PT_VEHICLE_ID_REQUEST_EID = 0x0002
PT_VEHICLE_ID_REQUEST_VIN = 0x0003
PT_VEHICLE_ANNOUNCEMENT = 0x0004
PT_ROUTING_ACTIVATION_REQUEST = 0x0005
PT_ROUTING_ACTIVATION_RESPONSE = 0x0006
PT_ALIVE_CHECK_REQUEST = 0x0007
PT_ALIVE_CHECK_RESPONSE = 0x0008
PT_ENTITY_STATUS_REQUEST = 0x4001
PT_ENTITY_STATUS_RESPONSE = 0x4002
PT_POWER_MODE_REQUEST = 0x4003
PT_POWER_MODE_RESPONSE = 0x4004
PT_DIAGNOSTIC_MESSAGE = 0x8001
PT_DIAGNOSTIC_ACK = 0x8002
PT_DIAGNOSTIC_NACK = 0x8003
# Backwards-compatible alias (pre-2019-full-DoIP name).
DOIP_PAYLOAD_DIAGNOSTIC = PT_DIAGNOSTIC_MESSAGE

# Generic DoIP header NACK codes (ISO 13400-2 Table 14).
GENERIC_NACK_INCORRECT_PATTERN = 0x00
GENERIC_NACK_UNKNOWN_PAYLOAD_TYPE = 0x01
GENERIC_NACK_MESSAGE_TOO_LARGE = 0x02
GENERIC_NACK_OUT_OF_MEMORY = 0x03
GENERIC_NACK_INVALID_PAYLOAD_LENGTH = 0x04

# Routing activation response codes (ISO 13400-2 Table 21).
ROUTING_UNKNOWN_SOURCE_ADDRESS = 0x00
ROUTING_ALL_SOCKETS_IN_USE = 0x01
ROUTING_SOURCE_ADDRESS_DIFFERENT = 0x02
ROUTING_ALREADY_REGISTERED = 0x03
ROUTING_MISSING_AUTHENTICATION = 0x04
ROUTING_REJECTED_CONFIRMATION = 0x05
ROUTING_UNSUPPORTED_ACTIVATION_TYPE = 0x06
ROUTING_SUCCESS = 0x10
# Activation types: 0x00 default, 0x01 WWH-OBD. OEM types (0xE0-0xFE)
# need authentication we do not implement -> 0x06.
SUPPORTED_ACTIVATION_TYPES = (0x00, 0x01)

# Diagnostic message ACK/NACK codes (ISO 13400-2 Tables 24/26).
DIAG_ACK_CODE = 0x00
DIAG_NACK_INVALID_SOURCE_ADDRESS = 0x02
DIAG_NACK_UNKNOWN_TARGET_ADDRESS = 0x03
DIAG_NACK_MESSAGE_TOO_LARGE = 0x04

DEFAULT_ECU_LOGICAL_ADDRESS = 0x0001
DEFAULT_TESTER_LOGICAL_ADDRESS = 0x0E80
DEFAULT_EID = "02:00:00:00:00:01"
DEFAULT_GID = "02:00:00:00:00:01"
MAX_TCP_SOCKETS = 8
MAX_DOIP_PAYLOAD = 8192  # advertised as entity max data size

SID_CLEAR_DTC = 0x14
SID_READ_DTC = 0x19
SID_SESSION_CONTROL = 0x10
SID_ECU_RESET = 0x11
SID_READ_DID = 0x22
SID_SECURITY_ACCESS = 0x27
SID_ROUTINE_CONTROL = 0x31
SID_TESTER_PRESENT = 0x3E

SESSION_DEFAULT = 0x01
SESSION_PROGRAMMING = 0x02
SESSION_EXTENDED = 0x03

NRC_SERVICE_NOT_SUPPORTED = 0x11
NRC_SUBFUNCTION_NOT_SUPPORTED = 0x12
NRC_INCORRECT_MESSAGE_LENGTH = 0x13
NRC_CONDITIONS_NOT_CORRECT = 0x22
NRC_REQUEST_SEQUENCE_ERROR = 0x24
NRC_REQUEST_OUT_OF_RANGE = 0x31
NRC_SECURITY_ACCESS_DENIED = 0x33
NRC_INVALID_KEY = 0x35

DID_VIN = 0xF190
DID_SOFTWARE_VERSION = 0xF189
DID_HARDWARE_VERSION = 0xF191
DID_SERIAL_NUMBER = 0xF18C
DID_ECU_STATE = 0xF100
DID_APPLICATION_LIST = 0xF101
DID_DLT_LOGS = 0xF102
DID_HEALTH_STATUS = 0xF103
DID_NATIVE_APPS = 0xF104
DID_NETWORK_MANAGEMENT = 0xF105
DID_FAULT_MEMORY = 0xF106

ROUTINE_RESTART_APPLICATION = 0xFF01
ROUTINE_NATIVE_APP = 0xFF10

_SECURITY_MASK = 0xDEADBEEF


def compute_security_key(seed: int) -> int:
    """Seed/key algorithm (documented for testers in docs/architecture.md).

    key = rotate_left_32(seed XOR 0xDEADBEEF, 3)
    """
    value = (seed ^ _SECURITY_MASK) & 0xFFFFFFFF
    return ((value << 3) | (value >> 29)) & 0xFFFFFFFF


def encode_doip_frame(payload_type: int, payload: bytes = b"") -> bytes:
    header = DOIP_HEADER.pack(
        DOIP_PROTOCOL_VERSION,
        0xFF - DOIP_PROTOCOL_VERSION,
        payload_type,
        len(payload),
    )
    return header + payload


def _parse_hex_bytes(value, default: str) -> bytes:
    """Parse '02:00:..' / '0200..' / bytes into exactly 6 bytes."""
    if isinstance(value, (bytes, bytearray)) and len(value) == 6:
        return bytes(value)
    text = str(value or default).replace(":", "").replace("-", "")
    try:
        raw = bytes.fromhex(text)
    except ValueError:
        raw = bytes.fromhex(default.replace(":", ""))
    return (raw + b"\x00" * 6)[:6]


class _TesterSession:
    """Per-TCP-connection DoIP + UDS state."""

    def __init__(self) -> None:
        self.session = SESSION_DEFAULT
        self.security_unlocked = False
        self.pending_seed: int | None = None
        # DoIP routing activation state for this connection.
        self.routing_activated = False
        self.tester_address: int | None = None
        self.activation_type: int | None = None


class DiagnosticManager:
    def __init__(
        self,
        bind_host: str,
        port: int,
        ecu_identity: dict,
        state_manager=None,
        execution_manager=None,
        dlt=None,
        health_manager=None,
        doip_config: dict | None = None,
        native_app_manager=None,
    ) -> None:
        self._bind_host = bind_host
        self._port = port
        self._identity = ecu_identity
        self._state_manager = state_manager
        self._execution_manager = execution_manager
        self._dlt = dlt
        self._health = health_manager
        self._native_apps = native_app_manager
        cfg = doip_config or {}
        self.logical_address = int(
            cfg.get("logical_address", DEFAULT_ECU_LOGICAL_ADDRESS)
        ) & 0xFFFF
        self.default_tester_address = int(
            cfg.get(
                "default_tester_logical_address",
                DEFAULT_TESTER_LOGICAL_ADDRESS,
            )
        ) & 0xFFFF
        self.eid = _parse_hex_bytes(cfg.get("eid"), DEFAULT_EID)
        self.gid = _parse_hex_bytes(cfg.get("gid"), DEFAULT_GID)
        self._announcement_enabled = bool(
            cfg.get("announcement_enabled", True)
        )
        self._announcement_target = str(
            cfg.get("announcement_target", "255.255.255.255")
        )
        self._announcement_port = int(
            cfg.get("announcement_port", port)
        )
        self._socket: socket.socket | None = None
        self._udp_socket: socket.socket | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._udp_thread: threading.Thread | None = None
        self._network_manager = None
        self._fault_memory = None
        self._restart_callback = None
        self._ecu_info = None
        self._clients: list[socket.socket] = []
        self._clients_lock = threading.Lock()

    # Wired after construction (Execution Manager owns this app, so the
    # reference cannot exist before registration).
    def bind_execution_manager(self, execution_manager) -> None:
        self._execution_manager = execution_manager

    def bind_native_app_manager(self, native_app_manager) -> None:
        self._native_apps = native_app_manager

    def bind_fault_memory(self, fault_memory) -> None:
        self._fault_memory = fault_memory

    def bind_network_manager(self, network_manager) -> None:
        self._network_manager = network_manager

    def bind_restart_callback(self, callback) -> None:
        self._restart_callback = callback

    def bind_ecu_info(self, provider) -> None:
        self._ecu_info = provider

    def start(self) -> None:
        self._stop_event.clear()
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._socket.bind((self._bind_host, self._port))
        self._socket.listen(MAX_TCP_SOCKETS)
        self._socket.settimeout(0.2)
        self._thread = threading.Thread(
            target=self._accept_loop, name="diagnostics", daemon=True
        )
        self._thread.start()
        self._bind_udp_socket()
        self._udp_thread = threading.Thread(
            target=self._udp_loop, name="diagnostics-udp", daemon=True
        )
        self._udp_thread.start()
        self._log(
            f"DoIP entity 0x{self.logical_address:04X} listening on "
            f"tcp+udp/{self._port} (ISO 13400-2:2019)"
        )
        if self._announcement_enabled:
            threading.Thread(
                target=self._announce_on_startup,
                name="doip-announce",
                daemon=True,
            ).start()

    def stop(self) -> None:
        self._stop_event.set()
        with self._clients_lock:
            clients = list(self._clients)
        for client in clients:
            try:
                client.close()
            except OSError:
                pass
        if self._socket:
            self._socket.close()
            self._socket = None
        if self._udp_socket:
            self._udp_socket.close()
            self._udp_socket = None
        for thread in (self._thread, self._udp_thread):
            if thread:
                thread.join(timeout=2)
        self._thread = None
        self._udp_thread = None

    # -- payload builders ---------------------------------------------------
    def vehicle_announcement_payload(self) -> bytes:
        vin = self._identity.get("vin", "").encode("ascii", "replace")
        vin = (vin + b"\x00" * 17)[:17]
        return (
            vin
            + struct.pack(">H", self.logical_address)
            + self.eid
            + self.gid
            + bytes([0x00])  # further action required: none
            + bytes([0x00])  # VIN/GID sync status: synchronized
        )

    def _generic_nack(self, code: int) -> bytes:
        return encode_doip_frame(PT_GENERIC_NACK, bytes([code]))

    def _diag_ack(self, tester_address: int) -> bytes:
        return encode_doip_frame(
            PT_DIAGNOSTIC_ACK,
            struct.pack(
                ">HHB", self.logical_address, tester_address, DIAG_ACK_CODE
            ),
        )

    def _diag_nack(self, tester_address: int, code: int) -> bytes:
        return encode_doip_frame(
            PT_DIAGNOSTIC_NACK,
            struct.pack(
                ">HHB", self.logical_address, tester_address, code
            ),
        )

    def _entity_status_payload(self) -> bytes:
        with self._clients_lock:
            open_sockets = len(self._clients)
        return struct.pack(
            ">BBBI",
            0x01,  # node type: DoIP node (not a gateway)
            MAX_TCP_SOCKETS,
            min(open_sockets, 255),
            MAX_DOIP_PAYLOAD,
        )

    # -- UDP: vehicle identification, entity status, power mode -------------
    def _bind_udp_socket(self) -> None:
        # Close the old socket first: with two sockets bound to the
        # same UDP port the kernel may deliver datagrams to the dying
        # one. The gap is sub-millisecond; UDP clients retry.
        old, self._udp_socket = self._udp_socket, None
        if old is not None:
            old.close()
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind((self._bind_host, self._port))
        sock.settimeout(0.2)
        self._udp_socket = sock

    def _udp_send(self, data: bytes, address) -> None:
        sock = self._udp_socket
        if sock is None:
            return
        try:
            used_fallback = send_datagram(sock, data, address)
        except OSError as exc:
            self._log(f"DoIP UDP send to {address} failed: {exc}")
            used_fallback = True  # socket may be left connected
        if used_fallback and not self._stop_event.is_set():
            # Sandbox connected-UDP fallback: rebind so later datagrams
            # are still delivered (same pattern as SOME/IP-SD).
            try:
                self._bind_udp_socket()
            except OSError as exc:
                self._log(f"DoIP UDP rebind failed: {exc}")

    def _announce_on_startup(self) -> None:
        """Unsolicited vehicle announcement, best effort (x3, 500 ms)."""
        frame = encode_doip_frame(
            PT_VEHICLE_ANNOUNCEMENT, self.vehicle_announcement_payload()
        )
        target = (self._announcement_target, self._announcement_port)
        for attempt in range(3):
            if self._stop_event.is_set():
                return
            # Throwaway socket: never disturb the listening socket,
            # broadcast/multicast may be unavailable in sandboxes.
            try:
                with socket.socket(
                    socket.AF_INET, socket.SOCK_DGRAM
                ) as sock:
                    sock.setsockopt(
                        socket.SOL_SOCKET, socket.SO_BROADCAST, 1
                    )
                    sock.sendto(frame, target)
            except OSError as exc:
                self._log(f"vehicle announcement skipped: {exc}")
                return
            if attempt < 2:
                self._stop_event.wait(0.5)
        self._log(f"vehicle announcement sent to {target[0]}:{target[1]}")

    def _udp_loop(self) -> None:
        while not self._stop_event.is_set():
            sock = self._udp_socket
            if sock is None:
                if self._stop_event.wait(0.05):
                    break
                continue  # mid-rebind
            try:
                data, address = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                if self._stop_event.is_set():
                    break
                continue  # socket rebound after a fallback send
            response = self._handle_udp_datagram(data)
            if response is not None:
                self._udp_send(response, address)

    def _handle_udp_datagram(self, data: bytes) -> bytes | None:
        if len(data) < DOIP_HEADER.size:
            return None  # too short to even NACK meaningfully
        version, inverse, payload_type, length = DOIP_HEADER.unpack_from(data)
        payload = data[DOIP_HEADER.size :]
        identification = payload_type in (
            PT_VEHICLE_ID_REQUEST,
            PT_VEHICLE_ID_REQUEST_EID,
            PT_VEHICLE_ID_REQUEST_VIN,
        )
        version_ok = (
            version == DOIP_PROTOCOL_VERSION
            and inverse == 0xFF - DOIP_PROTOCOL_VERSION
        ) or (
            identification
            and version == DOIP_VERSION_IDENTIFICATION
            and inverse == 0x00
        )
        if not version_ok:
            return self._generic_nack(GENERIC_NACK_INCORRECT_PATTERN)
        if length > MAX_DOIP_PAYLOAD:
            return self._generic_nack(GENERIC_NACK_MESSAGE_TOO_LARGE)
        if len(payload) < length:
            return self._generic_nack(
                GENERIC_NACK_INVALID_PAYLOAD_LENGTH
            )
        payload = payload[:length]

        if payload_type == PT_VEHICLE_ID_REQUEST:
            if length != 0:
                return self._generic_nack(
                    GENERIC_NACK_INVALID_PAYLOAD_LENGTH
                )
            return encode_doip_frame(
                PT_VEHICLE_ANNOUNCEMENT,
                self.vehicle_announcement_payload(),
            )
        if payload_type == PT_VEHICLE_ID_REQUEST_EID:
            if length != 6:
                return self._generic_nack(
                    GENERIC_NACK_INVALID_PAYLOAD_LENGTH
                )
            if payload != self.eid:
                return None  # not us: stay silent, per standard
            return encode_doip_frame(
                PT_VEHICLE_ANNOUNCEMENT,
                self.vehicle_announcement_payload(),
            )
        if payload_type == PT_VEHICLE_ID_REQUEST_VIN:
            if length != 17:
                return self._generic_nack(
                    GENERIC_NACK_INVALID_PAYLOAD_LENGTH
                )
            vin = self._identity.get("vin", "").encode("ascii", "replace")
            if payload != (vin + b"\x00" * 17)[:17]:
                return None  # not us: stay silent, per standard
            return encode_doip_frame(
                PT_VEHICLE_ANNOUNCEMENT,
                self.vehicle_announcement_payload(),
            )
        if payload_type == PT_ENTITY_STATUS_REQUEST:
            if length != 0:
                return self._generic_nack(
                    GENERIC_NACK_INVALID_PAYLOAD_LENGTH
                )
            return encode_doip_frame(
                PT_ENTITY_STATUS_RESPONSE, self._entity_status_payload()
            )
        if payload_type == PT_POWER_MODE_REQUEST:
            if length != 0:
                return self._generic_nack(
                    GENERIC_NACK_INVALID_PAYLOAD_LENGTH
                )
            # 0x01 = ready for diagnostics.
            return encode_doip_frame(PT_POWER_MODE_RESPONSE, bytes([0x01]))
        return self._generic_nack(GENERIC_NACK_UNKNOWN_PAYLOAD_TYPE)

    # -- TCP: routing activation, alive check, diagnostic messages ----------
    def _accept_loop(self) -> None:
        assert self._socket is not None
        while not self._stop_event.is_set():
            try:
                client, address = self._socket.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with self._clients_lock:
                self._clients.append(client)
            self._log(f"tester connected from {address[0]}:{address[1]}")
            threading.Thread(
                target=self._client_loop,
                args=(client,),
                name="diag-client",
                daemon=True,
            ).start()

    def _client_loop(self, client: socket.socket) -> None:
        session = _TesterSession()
        buffer = b""
        client.settimeout(30)
        try:
            while not self._stop_event.is_set():
                chunk = client.recv(4096)
                if not chunk:
                    break
                buffer += chunk
                while len(buffer) >= DOIP_HEADER.size:
                    version, inverse, payload_type, length = (
                        DOIP_HEADER.unpack_from(buffer)
                    )
                    if (
                        version != DOIP_PROTOCOL_VERSION
                        or inverse != 0xFF - DOIP_PROTOCOL_VERSION
                    ):
                        # Incorrect pattern format: close without a
                        # diagnostic answer (ISO 13400-2 header check).
                        return
                    if length > MAX_DOIP_PAYLOAD:
                        client.sendall(
                            self._generic_nack(
                                GENERIC_NACK_MESSAGE_TOO_LARGE
                            )
                        )
                        return
                    if len(buffer) < DOIP_HEADER.size + length:
                        break
                    payload = buffer[
                        DOIP_HEADER.size : DOIP_HEADER.size + length
                    ]
                    buffer = buffer[DOIP_HEADER.size + length :]
                    for frame in self._handle_tcp_message(
                        session, payload_type, payload
                    ):
                        client.sendall(frame)
        except OSError:
            pass
        finally:
            try:
                client.close()
            except OSError:
                pass
            with self._clients_lock:
                if client in self._clients:
                    self._clients.remove(client)

    def _handle_tcp_message(
        self, session: _TesterSession, payload_type: int, payload: bytes
    ) -> list[bytes]:
        if payload_type == PT_ROUTING_ACTIVATION_REQUEST:
            return [self._routing_activation(session, payload)]
        if payload_type == PT_ALIVE_CHECK_REQUEST:
            if len(payload) != 0:
                return [
                    self._generic_nack(
                        GENERIC_NACK_INVALID_PAYLOAD_LENGTH
                    )
                ]
            # Before routing activation there is no tester address to
            # report yet: answer 0x0000 (documented behaviour).
            address = session.tester_address or 0x0000
            return [
                encode_doip_frame(
                    PT_ALIVE_CHECK_RESPONSE, struct.pack(">H", address)
                )
            ]
        if payload_type == PT_DIAGNOSTIC_MESSAGE:
            return self._diagnostic_message(session, payload)
        if payload_type == PT_ENTITY_STATUS_REQUEST:
            if len(payload) != 0:
                return [
                    self._generic_nack(
                        GENERIC_NACK_INVALID_PAYLOAD_LENGTH
                    )
                ]
            return [
                encode_doip_frame(
                    PT_ENTITY_STATUS_RESPONSE,
                    self._entity_status_payload(),
                )
            ]
        if payload_type == PT_POWER_MODE_REQUEST:
            if len(payload) != 0:
                return [
                    self._generic_nack(
                        GENERIC_NACK_INVALID_PAYLOAD_LENGTH
                    )
                ]
            return [
                encode_doip_frame(PT_POWER_MODE_RESPONSE, bytes([0x01]))
            ]
        return [self._generic_nack(GENERIC_NACK_UNKNOWN_PAYLOAD_TYPE)]

    def _routing_activation(
        self, session: _TesterSession, payload: bytes
    ) -> bytes:
        # Source address (2) + activation type (1) + reserved (4)
        # [+ OEM-specific (4), tolerated and ignored].
        if len(payload) not in (7, 11):
            return self._generic_nack(
                GENERIC_NACK_INVALID_PAYLOAD_LENGTH
            )
        tester_address = struct.unpack_from(">H", payload, 0)[0]
        activation_type = payload[2]
        if tester_address in (0x0000, 0xFFFF, self.logical_address):
            code = ROUTING_UNKNOWN_SOURCE_ADDRESS
        elif activation_type not in SUPPORTED_ACTIVATION_TYPES:
            code = ROUTING_UNSUPPORTED_ACTIVATION_TYPE
        elif (
            session.routing_activated
            and session.tester_address != tester_address
        ):
            code = ROUTING_ALREADY_REGISTERED
        else:
            code = ROUTING_SUCCESS
            session.routing_activated = True
            session.tester_address = tester_address
            session.activation_type = activation_type
            self._log(
                f"routing activated for tester "
                f"0x{tester_address:04X} (type 0x{activation_type:02X})"
            )
        return encode_doip_frame(
            PT_ROUTING_ACTIVATION_RESPONSE,
            struct.pack(
                ">HHB",
                tester_address,
                self.logical_address,
                code,
            )
            + b"\x00" * 4,  # reserved (+ no OEM-specific field)
        )

    def _diagnostic_message(
        self, session: _TesterSession, payload: bytes
    ) -> list[bytes]:
        if len(payload) < 4:
            return [
                self._generic_nack(GENERIC_NACK_INVALID_PAYLOAD_LENGTH)
            ]
        source, target = struct.unpack_from(">HH", payload, 0)
        uds = payload[4:]
        if not session.routing_activated:
            return [
                self._diag_nack(
                    source, DIAG_NACK_INVALID_SOURCE_ADDRESS
                )
            ]
        if source != session.tester_address:
            return [
                self._diag_nack(
                    source, DIAG_NACK_INVALID_SOURCE_ADDRESS
                )
            ]
        if target != self.logical_address:
            return [
                self._diag_nack(
                    source, DIAG_NACK_UNKNOWN_TARGET_ADDRESS
                )
            ]
        if len(uds) > MAX_DOIP_PAYLOAD - 4:
            return [
                self._diag_nack(source, DIAG_NACK_MESSAGE_TOO_LARGE)
            ]
        # Positive ACK first, then the UDS response (if any) as a
        # diagnostic message with addresses swapped.
        frames = [self._diag_ack(source)]
        response = self.handle_uds(session, uds)
        if response is not None:
            frames.append(
                encode_doip_frame(
                    PT_DIAGNOSTIC_MESSAGE,
                    struct.pack(
                        ">HH", self.logical_address, source
                    )
                    + response,
                )
            )
        return frames

    # -- UDS services ---------------------------------------------------------
    def handle_uds(
        self, session: _TesterSession, request: bytes
    ) -> bytes | None:
        if not request:
            return None
        sid = request[0]
        handler = {
            SID_CLEAR_DTC: self._clear_dtc,
            SID_READ_DTC: self._read_dtc,
            SID_SESSION_CONTROL: self._session_control,
            SID_ECU_RESET: self._ecu_reset,
            SID_READ_DID: self._read_did,
            SID_SECURITY_ACCESS: self._security_access,
            SID_ROUTINE_CONTROL: self._routine_control,
            SID_TESTER_PRESENT: self._tester_present,
        }.get(sid)
        if handler is None:
            return self._negative(sid, NRC_SERVICE_NOT_SUPPORTED)
        return handler(session, request)

    @staticmethod
    def _negative(sid: int, nrc: int) -> bytes:
        return bytes([0x7F, sid, nrc])

    def _session_control(
        self, session: _TesterSession, request: bytes
    ) -> bytes:
        if len(request) < 2:
            return self._negative(
                SID_SESSION_CONTROL, NRC_SUBFUNCTION_NOT_SUPPORTED
            )
        subfunction = request[1] & 0x7F
        suppress = bool(request[1] & 0x80)
        if subfunction not in (
            SESSION_DEFAULT,
            SESSION_PROGRAMMING,
            SESSION_EXTENDED,
        ):
            return self._negative(
                SID_SESSION_CONTROL, NRC_SUBFUNCTION_NOT_SUPPORTED
            )
        session.session = subfunction
        if subfunction == SESSION_DEFAULT:
            session.security_unlocked = False
            session.pending_seed = None
        self._log(f"diagnostic session -> 0x{subfunction:02X}")
        if suppress:
            return None
        # P2 / P2* timing parameters (50 ms / 5000 ms), ISO 14229 style.
        return bytes([0x50, subfunction]) + struct.pack(">HH", 50, 500)

    def _ecu_reset(self, session: _TesterSession, request: bytes) -> bytes:
        if len(request) < 2 or (request[1] & 0x7F) != 0x01:
            return self._negative(
                SID_ECU_RESET, NRC_SUBFUNCTION_NOT_SUPPORTED
            )
        session.session = SESSION_DEFAULT
        session.security_unlocked = False
        session.pending_seed = None
        self._log("ECU reset requested by tester (11 01): restarting")
        if self._restart_callback is not None:
            # Positive response goes out first; restart right after.
            timer = threading.Timer(0.2, self._restart_callback)
            timer.daemon = True
            timer.start()
        return bytes([0x51, 0x01])

    def _read_did(self, session: _TesterSession, request: bytes) -> bytes:
        if len(request) < 3:
            return self._negative(SID_READ_DID, NRC_REQUEST_OUT_OF_RANGE)
        did = struct.unpack_from(">H", request, 1)[0]
        value = self._did_value(did)
        if value is None:
            return self._negative(SID_READ_DID, NRC_REQUEST_OUT_OF_RANGE)
        return bytes([0x62]) + struct.pack(">H", did) + value

    def _did_value(self, did: int) -> bytes | None:
        identity = self._identity
        if did == DID_VIN:
            return identity.get("vin", "").encode("ascii")
        if did == DID_SOFTWARE_VERSION:
            return identity.get("software_version", "").encode("ascii")
        if did == DID_HARDWARE_VERSION:
            return identity.get("hardware_version", "").encode("ascii")
        if did == DID_SERIAL_NUMBER:
            return identity.get("serial_number", "").encode("ascii")
        if did == DID_ECU_STATE:
            state = (
                self._state_manager.state.value
                if self._state_manager
                else "Unknown"
            )
            history = (
                self._state_manager.history if self._state_manager else []
            )
            info = self._ecu_info() if self._ecu_info else {}
            return json.dumps(
                {"state": state, "history": history, **info}
            ).encode("utf-8")
        if did == DID_APPLICATION_LIST:
            apps = (
                self._execution_manager.list_apps()
                if self._execution_manager
                else []
            )
            return json.dumps({"applications": apps}).encode("utf-8")
        if did == DID_DLT_LOGS:
            logs = self._dlt.query(limit=50) if self._dlt else []
            return json.dumps({"logs": logs}).encode("utf-8")
        if did == DID_HEALTH_STATUS:
            status = self._health.status() if self._health else {}
            return json.dumps({"health": status}).encode("utf-8")
        if did == DID_NATIVE_APPS:
            status = (
                self._native_apps.status()
                if self._native_apps
                else {"platform": {}, "apps": []}
            )
            return json.dumps(status).encode("utf-8")
        if did == DID_NETWORK_MANAGEMENT:
            status = (
                self._network_manager.status()
                if self._network_manager
                else {"nm_state": "Unknown"}
            )
            return json.dumps(status).encode("utf-8")
        if did == DID_FAULT_MEMORY:
            status = (
                self._fault_memory.status()
                if self._fault_memory
                else {"stored_dtcs": 0, "dtcs": [], "catalog": []}
            )
            return json.dumps(status).encode("utf-8")
        return None

    def _read_dtc(self, session, request: bytes) -> bytes:
        """UDS 0x19 ReadDTCInformation.

        0x01 number by status mask, 0x02 DTCs by status mask,
        0x06 extended data record (JSON), 0x0A supported DTCs.
        """
        if self._fault_memory is None:
            return self._negative(SID_READ_DTC, NRC_CONDITIONS_NOT_CORRECT)
        if len(request) < 2:
            return self._negative(
                SID_READ_DTC, NRC_INCORRECT_MESSAGE_LENGTH
            )
        subfunction = request[1] & 0x7F
        from ecu.fault_memory.fault_memory import (
            DTC_FORMAT_ISO_14229,
            STATUS_AVAILABILITY_MASK,
        )

        if subfunction in (0x01, 0x02):
            if len(request) < 3:
                return self._negative(
                    SID_READ_DTC, NRC_INCORRECT_MESSAGE_LENGTH
                )
            dtcs = self._fault_memory.dtcs_by_status_mask(request[2])
            if subfunction == 0x01:
                return (
                    bytes([0x59, 0x01, STATUS_AVAILABILITY_MASK,
                           DTC_FORMAT_ISO_14229])
                    + struct.pack(">H", len(dtcs))
                )
            body = b"".join(
                entry["code"].to_bytes(3, "big")
                + bytes([entry["status"]])
                for entry in dtcs
            )
            return bytes([0x59, 0x02, STATUS_AVAILABILITY_MASK]) + body
        if subfunction == 0x06:
            if len(request) < 6:
                return self._negative(
                    SID_READ_DTC, NRC_INCORRECT_MESSAGE_LENGTH
                )
            code = int.from_bytes(request[2:5], "big")
            record = request[5]
            data = self._fault_memory.extended_data(code)
            if data is None:
                return self._negative(SID_READ_DTC, NRC_REQUEST_OUT_OF_RANGE)
            return (
                bytes([0x59, 0x06])
                + code.to_bytes(3, "big")
                + bytes([data["status"], record])
                + json.dumps(data).encode("utf-8")
            )
        if subfunction == 0x0A:
            body = b"".join(
                entry["code"].to_bytes(3, "big")
                + bytes([entry["status"]])
                for entry in self._fault_memory.supported_dtcs()
            )
            return bytes([0x59, 0x0A, STATUS_AVAILABILITY_MASK]) + body
        return self._negative(
            SID_READ_DTC, NRC_SUBFUNCTION_NOT_SUPPORTED
        )

    def _clear_dtc(self, session, request: bytes) -> bytes:
        """UDS 0x14 ClearDiagnosticInformation (extended session)."""
        if len(request) < 4:
            return self._negative(
                SID_CLEAR_DTC, NRC_INCORRECT_MESSAGE_LENGTH
            )
        if session.session != SESSION_EXTENDED:
            return self._negative(
                SID_CLEAR_DTC, NRC_CONDITIONS_NOT_CORRECT
            )
        if self._fault_memory is None:
            return self._negative(
                SID_CLEAR_DTC, NRC_CONDITIONS_NOT_CORRECT
            )
        group = int.from_bytes(request[1:4], "big")
        if not self._fault_memory.clear(group):
            return self._negative(SID_CLEAR_DTC, NRC_REQUEST_OUT_OF_RANGE)
        return bytes([0x54])

    def _security_access(
        self, session: _TesterSession, request: bytes
    ) -> bytes:
        if len(request) < 2:
            return self._negative(
                SID_SECURITY_ACCESS, NRC_SUBFUNCTION_NOT_SUPPORTED
            )
        subfunction = request[1]
        if subfunction == 0x01:  # request seed
            if session.security_unlocked:
                return bytes([0x67, 0x01]) + struct.pack(">I", 0)
            session.pending_seed = secrets.randbits(32)
            return bytes([0x67, 0x01]) + struct.pack(
                ">I", session.pending_seed
            )
        if subfunction == 0x02:  # send key
            if session.pending_seed is None:
                return self._negative(
                    SID_SECURITY_ACCESS, NRC_REQUEST_SEQUENCE_ERROR
                )
            if len(request) < 6:
                return self._negative(
                    SID_SECURITY_ACCESS, NRC_INVALID_KEY
                )
            key = struct.unpack_from(">I", request, 2)[0]
            expected = compute_security_key(session.pending_seed)
            session.pending_seed = None
            if key != expected:
                self._log("security access: invalid key")
                if self._fault_memory is not None:
                    self._fault_memory.report(
                        0xE40001, "invalid security key"
                    )
                return self._negative(
                    SID_SECURITY_ACCESS, NRC_INVALID_KEY
                )
            session.security_unlocked = True
            self._log("security access unlocked")
            return bytes([0x67, 0x02])
        return self._negative(
            SID_SECURITY_ACCESS, NRC_SUBFUNCTION_NOT_SUPPORTED
        )

    def _routine_control(
        self, session: _TesterSession, request: bytes
    ) -> bytes:
        if len(request) < 4:
            return self._negative(
                SID_ROUTINE_CONTROL, NRC_REQUEST_OUT_OF_RANGE
            )
        subfunction = request[1]
        routine_id = struct.unpack_from(">H", request, 2)[0]
        if routine_id == ROUTINE_RESTART_APPLICATION:
            return self._routine_restart(session, subfunction, request)
        if routine_id == ROUTINE_NATIVE_APP:
            return self._routine_native_app(session, subfunction, request)
        return self._negative(
            SID_ROUTINE_CONTROL, NRC_REQUEST_OUT_OF_RANGE
        )

    def _routine_gate(self, session: _TesterSession) -> bytes | None:
        """Extended session + security unlock, or the NRC to send."""
        if session.session != SESSION_EXTENDED:
            return self._negative(
                SID_ROUTINE_CONTROL, NRC_CONDITIONS_NOT_CORRECT
            )
        if not session.security_unlocked:
            return self._negative(
                SID_ROUTINE_CONTROL, NRC_SECURITY_ACCESS_DENIED
            )
        return None

    def _routine_restart(
        self, session: _TesterSession, subfunction: int, request: bytes
    ) -> bytes:
        if subfunction != 0x01:  # startRoutine only
            return self._negative(
                SID_ROUTINE_CONTROL, NRC_SUBFUNCTION_NOT_SUPPORTED
            )
        gate = self._routine_gate(session)
        if gate is not None:
            return gate
        app_name = request[4:].decode("utf-8", errors="replace").strip()
        if not app_name or self._execution_manager is None:
            return self._negative(
                SID_ROUTINE_CONTROL, NRC_REQUEST_OUT_OF_RANGE
            )
        try:
            info = self._execution_manager.restart_app(app_name)
        except (KeyError, RuntimeError) as exc:
            self._log(f"routine restart failed: {exc}")
            return self._negative(
                SID_ROUTINE_CONTROL, NRC_REQUEST_OUT_OF_RANGE
            )
        payload = json.dumps(info).encode("utf-8")
        return (
            bytes([0x71, 0x01])
            + struct.pack(">H", ROUTINE_RESTART_APPLICATION)
            + payload
        )

    def _routine_native_app(
        self, session: _TesterSession, subfunction: int, request: bytes
    ) -> bytes:
        """Routine 0xFF10: native test app control.

        Subfunction 0x01 startRoutine, 0x02 stopRoutine,
        0x03 requestRoutineResults. The routine option record is a
        UTF-8 JSON object, e.g.
        {"app": "cpu_burnout", "duration_sec": 2, "threads": 1,
         "intensity_percent": 50}
        Start/stop need extended session + security unlock; results
        are readable without (same as DID 0xF104).
        """
        if subfunction not in (0x01, 0x02, 0x03):
            return self._negative(
                SID_ROUTINE_CONTROL, NRC_SUBFUNCTION_NOT_SUPPORTED
            )
        if self._native_apps is None:
            return self._negative(
                SID_ROUTINE_CONTROL, NRC_CONDITIONS_NOT_CORRECT
            )
        if subfunction in (0x01, 0x02):
            gate = self._routine_gate(session)
            if gate is not None:
                return gate
        try:
            options = json.loads(request[4:].decode("utf-8"))
            if not isinstance(options, dict):
                raise ValueError("options must be a JSON object")
            app_name = options.pop("app")
            if not isinstance(app_name, str) or not app_name:
                raise ValueError("options.app must be a non-empty string")
        except (ValueError, KeyError, UnicodeDecodeError) as exc:
            self._log(f"native app routine: bad options: {exc}")
            return self._negative(
                SID_ROUTINE_CONTROL, NRC_INCORRECT_MESSAGE_LENGTH
            )
        # Import here to keep the diagnostic manager usable standalone.
        from ecu.native_app_manager import NativeAppError

        try:
            if subfunction == 0x01:
                info = self._native_apps.start_app(app_name, options)
            elif subfunction == 0x02:
                info = self._native_apps.stop_app(app_name)
            else:
                info = self._native_apps.app_status(app_name)
        except NativeAppError as exc:
            self._log(f"native app routine failed: {exc}")
            return self._negative(SID_ROUTINE_CONTROL, exc.nrc)
        payload = json.dumps(info).encode("utf-8")
        return (
            bytes([0x71, subfunction])
            + struct.pack(">H", ROUTINE_NATIVE_APP)
            + payload
        )

    def _tester_present(
        self, session: _TesterSession, request: bytes
    ) -> bytes | None:
        if len(request) >= 2 and request[1] & 0x80:
            return None  # suppress positive response
        return bytes([0x7E, 0x00])

    def _log(self, message: str) -> None:
        if self._dlt:
            self._dlt.info("DIAG", message)
