"""Diagnostic Manager: UDS (ISO 14229) over DoIP (ISO 13400-2:2019).

Transport: TCP port 13400 (the DoIP port). Each frame is an 8-byte DoIP
header — protocol version 0x03 (ISO 13400-2:2019), inverse 0xFC,
 payload type 0x8001
(diagnostic message), payload length — followed by the UDS payload.

Supported services:

    0x10 DiagnosticSessionControl   0x01 default / 0x02 programming /
                                    0x03 extended
    0x11 ECUReset                   0x01 hard reset (session + state)
    0x22 ReadDataByIdentifier       VIN, versions, ECU state, app list,
                                    recent DLT logs, health status
    0x27 SecurityAccess             seed/key (level 0x01/0x02)
    0x31 RoutineControl             0xFF01 restart application by name
                                    (extended session + security unlock)
    0x3E TesterPresent

Negative responses use 0x7F <SID> <NRC> with standard NRC values.
"""

from __future__ import annotations

import json
import secrets
import socket
import struct
import threading

DOIP_HEADER = struct.Struct(">BBHI")
# ISO 13400-2:2019 is DoIP protocol version 0x03 (0x01 = 2010, 0x02 = 2012).
DOIP_PROTOCOL_VERSION = 0x03
DOIP_PAYLOAD_DIAGNOSTIC = 0x8001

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

ROUTINE_RESTART_APPLICATION = 0xFF01

_SECURITY_MASK = 0xDEADBEEF


def compute_security_key(seed: int) -> int:
    """Seed/key algorithm (documented for testers in docs/architecture.md).

    key = rotate_left_32(seed XOR 0xDEADBEEF, 3)
    """
    value = (seed ^ _SECURITY_MASK) & 0xFFFFFFFF
    return ((value << 3) | (value >> 29)) & 0xFFFFFFFF


def encode_doip_frame(uds_payload: bytes) -> bytes:
    header = DOIP_HEADER.pack(
        DOIP_PROTOCOL_VERSION,
        0xFF - DOIP_PROTOCOL_VERSION,
        DOIP_PAYLOAD_DIAGNOSTIC,
        len(uds_payload),
    )
    return header + uds_payload


class _TesterSession:
    def __init__(self) -> None:
        self.session = SESSION_DEFAULT
        self.security_unlocked = False
        self.pending_seed: int | None = None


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
    ) -> None:
        self._bind_host = bind_host
        self._port = port
        self._identity = ecu_identity
        self._state_manager = state_manager
        self._execution_manager = execution_manager
        self._dlt = dlt
        self._health = health_manager
        self._socket: socket.socket | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._clients: list[socket.socket] = []

    # Wired after construction (Execution Manager owns this app, so the
    # reference cannot exist before registration).
    def bind_execution_manager(self, execution_manager) -> None:
        self._execution_manager = execution_manager

    def start(self) -> None:
        self._stop_event.clear()
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._socket.bind((self._bind_host, self._port))
        self._socket.listen(8)
        self._socket.settimeout(0.2)
        self._thread = threading.Thread(
            target=self._accept_loop, name="diagnostics", daemon=True
        )
        self._thread.start()
        self._log(f"diagnostics listening on tcp/{self._port}")

    def stop(self) -> None:
        self._stop_event.set()
        for client in list(self._clients):
            try:
                client.close()
            except OSError:
                pass
        if self._socket:
            self._socket.close()
            self._socket = None
        if self._thread:
            self._thread.join(timeout=2)
            self._thread = None

    # -- networking ---------------------------------------------------------
    def _accept_loop(self) -> None:
        assert self._socket is not None
        while not self._stop_event.is_set():
            try:
                client, address = self._socket.accept()
            except socket.timeout:
                continue
            except OSError:
                break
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
                        or payload_type != DOIP_PAYLOAD_DIAGNOSTIC
                    ):
                        return
                    if len(buffer) < DOIP_HEADER.size + length:
                        break
                    uds = buffer[
                        DOIP_HEADER.size : DOIP_HEADER.size + length
                    ]
                    buffer = buffer[DOIP_HEADER.size + length :]
                    response = self.handle_uds(session, uds)
                    if response is not None:
                        client.sendall(encode_doip_frame(response))
        except OSError:
            pass
        finally:
            try:
                client.close()
            except OSError:
                pass
            if client in self._clients:
                self._clients.remove(client)

    # -- UDS services ---------------------------------------------------------
    def handle_uds(
        self, session: _TesterSession, request: bytes
    ) -> bytes | None:
        if not request:
            return None
        sid = request[0]
        handler = {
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
        self._log("ECU reset requested by tester")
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
            return json.dumps(
                {"state": state, "history": history}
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
        return None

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
        if subfunction != 0x01:  # startRoutine only
            return self._negative(
                SID_ROUTINE_CONTROL, NRC_SUBFUNCTION_NOT_SUPPORTED
            )
        if routine_id != ROUTINE_RESTART_APPLICATION:
            return self._negative(
                SID_ROUTINE_CONTROL, NRC_REQUEST_OUT_OF_RANGE
            )
        if session.session != SESSION_EXTENDED:
            return self._negative(
                SID_ROUTINE_CONTROL, NRC_CONDITIONS_NOT_CORRECT
            )
        if not session.security_unlocked:
            return self._negative(
                SID_ROUTINE_CONTROL, NRC_SECURITY_ACCESS_DENIED
            )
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
            + struct.pack(">H", routine_id)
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
