"""UDS diagnostic client over DoIP (ISO 13400-2:2019).

Written from the protocol description in docs/protocols.md, not by
importing ECU code, so the tests verify the wire format independently.

DoIP flow implemented here:

1. (Optional, UDP) vehicle identification request -> announcement
   with VIN, ECU logical address, EID/GID.
2. TCP connect + routing activation (tester logical address 0x0E80,
   activation type 0x00) — required before diagnostic messages.
3. Diagnostic message 0x8001 (source + target + UDS); the ECU first
   sends a positive ACK 0x8002, then the UDS response in 0x8001
   with addresses swapped. A negative ACK 0x8003 raises DoIpNack.
4. Alive check 0x0007 -> 0x0008; entity status 0x4001 -> 0x4002;
   power mode 0x4003 -> 0x4004 (UDP or TCP).
"""

from __future__ import annotations

import json
import socket
import struct
import time

try:
    from framework.packet_capture import record_packet as _record
except Exception:  # noqa: BLE001
    def _record(*args, **kwargs):
        pass

DOIP_HEADER = struct.Struct(">BBHI")
DOIP_VERSION = 0x03  # ISO 13400-2:2019
TESTER_LOGICAL_ADDRESS = 0x0E80
ECU_LOGICAL_ADDRESS = 0x0001


class NegativeResponse(Exception):
    """UDS negative response (0x7F <SID> <NRC>)."""

    def __init__(self, sid: int, nrc: int) -> None:
        super().__init__(f"NRC 0x{nrc:02X} for SID 0x{sid:02X}")
        self.sid = sid
        self.nrc = nrc


class DoIpNack(Exception):
    """Diagnostic message negative ACK (payload type 0x8003)."""

    def __init__(self, code: int) -> None:
        super().__init__(f"DoIP diagnostic NACK code 0x{code:02X}")
        self.code = code


class DoIpGenericNack(Exception):
    """Generic DoIP header NACK (payload type 0x0000)."""

    def __init__(self, code: int) -> None:
        super().__init__(f"DoIP generic header NACK code 0x{code:02X}")
        self.code = code


def compute_security_key(seed: int) -> int:
    """Documented seed/key algorithm: rotl32(seed XOR 0xDEADBEEF, 3)."""
    value = (seed ^ 0xDEADBEEF) & 0xFFFFFFFF
    return ((value << 3) | (value >> 29)) & 0xFFFFFFFF


def encode_frame(payload_type: int, payload: bytes = b"") -> bytes:
    return (
        DOIP_HEADER.pack(
            DOIP_VERSION, 0xFF - DOIP_VERSION, payload_type, len(payload)
        )
        + payload
    )


def decode_frame(data: bytes) -> tuple[int, bytes]:
    """Decode one complete DoIP frame -> (payload_type, payload)."""
    version, inverse, payload_type, length = DOIP_HEADER.unpack_from(data)
    assert version == DOIP_VERSION and inverse == 0xFC, (
        "bad DoIP header (expected ISO 13400-2:2019, version 0x03)"
    )
    payload = data[DOIP_HEADER.size : DOIP_HEADER.size + length]
    assert len(payload) == length, "truncated DoIP frame"
    return payload_type, payload


def parse_vehicle_announcement(payload: bytes) -> dict:
    assert len(payload) == 33, f"announcement length {len(payload)}"
    return {
        "vin": payload[0:17].decode("ascii"),
        "logical_address": struct.unpack_from(">H", payload, 17)[0],
        "eid": payload[19:25],
        "gid": payload[25:31],
        "further_action_required": payload[31],
        "vin_gid_sync_status": payload[32],
    }


def udp_request(
    host: str,
    port: int,
    payload_type: int,
    payload: bytes = b"",
    timeout: float = 2.0,
) -> tuple[int, bytes] | None:
    """Send one UDP DoIP request; return (type, payload) or None.

    None means no answer within the timeout (e.g. an EID/VIN-filtered
    identification request that does not match this ECU). Retries on
    a fresh socket, like the SOME/IP clients, because UDP is lossy
    and some sandboxes block unconnected sendto.
    """
    frame = encode_frame(payload_type, payload)
    for attempt in range(5):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(timeout)
        try:
            _record("tx", "doip", frame, dst_host=host, dst_port=port)
            try:
                sock.sendto(frame, (host, port))
            except PermissionError:
                sock.connect((host, port))
                sock.send(frame)
            data, _address = sock.recvfrom(4096)
            _record("rx", "doip", data, src_host=host, src_port=port)
            return decode_frame(data)
        except (socket.timeout, ConnectionRefusedError):
            if attempt < 4:
                time.sleep(0.1)
            continue
        finally:
            sock.close()
    return None


def discover_vehicle(
    host: str, port: int = 13400, timeout: float = 2.0
) -> dict | None:
    """Vehicle identification request (0x0001) -> announcement dict."""
    result = udp_request(host, port, 0x0001, timeout=timeout)
    if result is None:
        return None
    payload_type, payload = result
    assert payload_type == 0x0004, f"unexpected type 0x{payload_type:04X}"
    return parse_vehicle_announcement(payload)


class DiagnosticClient:
    def __init__(
        self,
        host: str,
        port: int = 13400,
        timeout: float = 5.0,
        tester_address: int = TESTER_LOGICAL_ADDRESS,
        ecu_address: int = ECU_LOGICAL_ADDRESS,
    ):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.tester_address = tester_address
        self.ecu_address = ecu_address
        self.routing_response_code: int | None = None
        self.last_ack_code: int | None = None
        self._socket: socket.socket | None = None

    def connect(self, activate_routing: bool = True) -> "DiagnosticClient":
        self._socket = socket.create_connection(
            (self.host, self.port), timeout=self.timeout
        )
        self._socket.settimeout(self.timeout)
        if activate_routing:
            code = self.routing_activation()
            assert code == 0x10, (
                f"routing activation failed, code 0x{code:02X}"
            )
        return self

    def close(self) -> None:
        if self._socket:
            self._socket.close()
            self._socket = None

    def __enter__(self) -> "DiagnosticClient":
        return self.connect()

    def __exit__(self, *exc) -> None:
        self.close()

    # -- DoIP transport -----------------------------------------------------
    def _send_frame(self, payload_type: int, payload: bytes = b"") -> None:
        assert self._socket is not None, "not connected"
        frame = encode_frame(payload_type, payload)
        _record("tx", "doip", frame, dst_host=self.host,
                dst_port=self.port, transport="tcp")
        self._socket.sendall(frame)

    def _recv_frame(self) -> tuple[int, bytes]:
        assert self._socket is not None, "not connected"
        header = self._recv_exactly(DOIP_HEADER.size)
        version, inverse, payload_type, length = DOIP_HEADER.unpack(header)
        assert version == DOIP_VERSION and inverse == 0xFC, (
            "bad DoIP header (expected ISO 13400-2:2019, version 0x03)"
        )
        payload = self._recv_exactly(length)
        _record("rx", "doip", header + payload, src_host=self.host,
                src_port=self.port, transport="tcp")
        return payload_type, payload

    def routing_activation(
        self,
        tester_address: int | None = None,
        activation_type: int = 0x00,
    ) -> int:
        """Routing activation request; returns the response code."""
        source = (
            self.tester_address
            if tester_address is None
            else tester_address
        )
        payload = (
            struct.pack(">HB", source, activation_type) + b"\x00" * 4
        )
        self._send_frame(0x0005, payload)
        payload_type, response = self._recv_frame()
        assert payload_type == 0x0006, (
            f"unexpected type 0x{payload_type:04X}"
        )
        assert len(response) == 9
        resp_tester, resp_ecu, code = struct.unpack_from(
            ">HHB", response, 0
        )
        assert resp_tester == source
        assert resp_ecu == self.ecu_address
        self.routing_response_code = code
        if code == 0x10:
            self.tester_address = source
        return code

    def alive_check(self) -> int:
        """Alive check request; returns the reported tester address."""
        self._send_frame(0x0007)
        payload_type, payload = self._recv_frame()
        assert payload_type == 0x0008, (
            f"unexpected type 0x{payload_type:04X}"
        )
        return struct.unpack_from(">H", payload, 0)[0]

    def entity_status(self) -> dict:
        self._send_frame(0x4001)
        payload_type, payload = self._recv_frame()
        assert payload_type == 0x4002, (
            f"unexpected type 0x{payload_type:04X}"
        )
        node_type, max_sockets, open_sockets, max_data = struct.unpack(
            ">BBBI", payload
        )
        return {
            "node_type": node_type,
            "max_open_sockets": max_sockets,
            "currently_open_sockets": open_sockets,
            "max_data_size": max_data,
        }

    def power_mode(self) -> int:
        self._send_frame(0x4003)
        payload_type, payload = self._recv_frame()
        assert payload_type == 0x4004, (
            f"unexpected type 0x{payload_type:04X}"
        )
        return payload[0]

    def request(self, uds_payload: bytes) -> bytes:
        """Send one UDS request, return the positive response payload.

        Consumes the diagnostic positive ACK (0x8002) that precedes
        the UDS response. Raises DoIpNack on a diagnostic NACK
        (0x8003), DoIpGenericNack on a header NACK (0x0000), and
        NegativeResponse on a UDS 0x7F response.
        """
        payload = (
            struct.pack(
                ">HH", self.tester_address, self.ecu_address
            )
            + uds_payload
        )
        self._send_frame(0x8001, payload)
        while True:
            payload_type, frame_payload = self._recv_frame()
            if payload_type == 0x8002:  # positive ACK, response follows
                source, target, ack_code = struct.unpack(
                    ">HHB", frame_payload
                )
                assert source == self.ecu_address
                assert target == self.tester_address
                self.last_ack_code = ack_code
                continue
            if payload_type == 0x8003:
                raise DoIpNack(frame_payload[4])
            if payload_type == 0x0000:
                raise DoIpGenericNack(frame_payload[0])
            if payload_type == 0x0007:
                # Entity alive-checks us: answer and keep waiting.
                self._send_frame(
                    0x0008, struct.pack(">H", self.tester_address)
                )
                continue
            assert payload_type == 0x8001, (
                f"unexpected DoIP payload type 0x{payload_type:04X}"
            )
            source, target = struct.unpack_from(">HH", frame_payload, 0)
            assert source == self.ecu_address
            assert target == self.tester_address
            response = frame_payload[4:]
            if response and response[0] == 0x7F:
                raise NegativeResponse(response[1], response[2])
            return response

    def _recv_exactly(self, count: int) -> bytes:
        assert self._socket is not None
        data = b""
        while len(data) < count:
            chunk = self._socket.recv(count - len(data))
            if not chunk:
                raise ConnectionError("ECU closed diagnostic connection")
            data += chunk
        return data

    # -- UDS services ---------------------------------------------------------
    def tester_present(self) -> bytes:
        return self.request(bytes([0x3E, 0x00]))

    def set_session(self, session: int) -> bytes:
        return self.request(bytes([0x10, session]))

    def ecu_reset(self) -> bytes:
        return self.request(bytes([0x11, 0x01]))

    def read_did(self, did: int) -> bytes:
        response = self.request(bytes([0x22]) + struct.pack(">H", did))
        assert response[0] == 0x62
        assert struct.unpack_from(">H", response, 1)[0] == did
        return response[3:]

    def read_did_text(self, did: int) -> str:
        return self.read_did(did).decode("ascii")

    def read_did_json(self, did: int) -> dict:
        return json.loads(self.read_did(did).decode("utf-8"))

    def security_unlock(self) -> None:
        seed_response = self.request(bytes([0x27, 0x01]))
        assert seed_response[:2] == bytes([0x67, 0x01])
        seed = struct.unpack_from(">I", seed_response, 2)[0]
        if seed == 0:
            return  # already unlocked
        key = compute_security_key(seed)
        response = self.request(bytes([0x27, 0x02]) + struct.pack(">I", key))
        assert response == bytes([0x67, 0x02])

    # -- native test apps (RoutineControl 0xFF10, DID 0xF104) --------
    def native_apps(self) -> dict:
        """DID 0xF104: platform + installed native apps and states."""
        return self.read_did_json(0xF104)

    def _native_app_routine(
        self, subfunction: int, options: dict
    ) -> dict:
        request = (
            bytes([0x31, subfunction])
            + struct.pack(">H", 0xFF10)
            + json.dumps(options).encode("utf-8")
        )
        response = self.request(request)
        assert response[:2] == bytes([0x71, subfunction])
        assert struct.unpack_from(">H", response, 2)[0] == 0xFF10
        return json.loads(response[4:].decode("utf-8"))

    def start_native_app(self, name: str, **parameters) -> dict:
        """Start a native app (extended session + unlock required)."""
        return self._native_app_routine(
            0x01, {"app": name, **parameters}
        )

    def stop_native_app(self, name: str) -> dict:
        return self._native_app_routine(0x02, {"app": name})

    def native_app_status(self, name: str) -> dict:
        """requestRoutineResults: state + last result JSON."""
        return self._native_app_routine(0x03, {"app": name})

    def wait_native_app(
        self, name: str, timeout: float = 30.0
    ) -> dict:
        """Poll DID 0xF104 until the app leaves the running state."""
        deadline = time.monotonic() + timeout
        while True:
            for app in self.native_apps()["apps"]:
                if app["name"] == name:
                    if app["state"] != "running":
                        return app
                    break
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"native app {name} still running after {timeout}s"
                )
            time.sleep(0.2)

    def restart_application(self, name: str) -> dict:
        request = (
            bytes([0x31, 0x01])
            + struct.pack(">H", 0xFF01)
            + name.encode("utf-8")
        )
        response = self.request(request)
        assert response[:2] == bytes([0x71, 0x01])
        return json.loads(response[4:].decode("utf-8"))
