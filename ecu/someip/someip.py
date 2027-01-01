"""SOME/IP application: VehicleService over UDP.

Implements the real SOME/IP wire header (AUTOSAR PRS_SOMEIPProtocol):

    Service ID (16) | Method/Event ID (16) | Length (32)
    Client ID (16)  | Session ID (16)
    Protocol Version (8) | Interface Version (8)
    Message Type (8)     | Return Code (8)
    Payload ...

``Length`` counts everything after the length field (8 header bytes +
payload). VehicleService (0x1234, instance 0x0001) provides:

    0x0001 GetSpeed          -> float32 km/h
    0x0002 SetCruiseTarget   float32 km/h -> float32 accepted target
    0x0003 GetOdometer       -> float64 km
    0x8001 SpeedChanged      event, float32 km/h (notification)

A tiny vehicle simulation moves the speed toward the cruise target and
notifies subscribers (registered through SOME/IP-SD) on change.
"""

from __future__ import annotations

import socket
import struct
import threading
from dataclasses import dataclass
from enum import IntEnum

from ecu.udp import send_datagram

HEADER = struct.Struct(">HHIHHBBBB")
HEADER_SIZE = HEADER.size  # 16
PROTOCOL_VERSION = 0x01
INTERFACE_VERSION = 0x01

SERVICE_ID = 0x1234
INSTANCE_ID = 0x0001
METHOD_GET_SPEED = 0x0001
METHOD_SET_CRUISE_TARGET = 0x0002
METHOD_GET_ODOMETER = 0x0003
EVENT_SPEED_CHANGED = 0x8001


class MessageType(IntEnum):
    REQUEST = 0x00
    REQUEST_NO_RETURN = 0x01
    NOTIFICATION = 0x02
    RESPONSE = 0x80
    ERROR = 0x81


class ReturnCode(IntEnum):
    E_OK = 0x00
    E_NOT_OK = 0x01
    E_UNKNOWN_SERVICE = 0x02
    E_UNKNOWN_METHOD = 0x03
    E_NOT_READY = 0x04
    E_TIMEOUT = 0x05
    E_WRONG_PROTOCOL_VERSION = 0x06
    E_WRONG_INTERFACE_VERSION = 0x07
    E_MALFORMED_MESSAGE = 0x09


@dataclass
class SomeIpMessage:
    service_id: int
    method_id: int
    client_id: int = 0
    session_id: int = 0
    protocol_version: int = PROTOCOL_VERSION
    interface_version: int = INTERFACE_VERSION
    message_type: int = MessageType.REQUEST
    return_code: int = ReturnCode.E_OK
    payload: bytes = b""


def encode_message(message: SomeIpMessage) -> bytes:
    length = 8 + len(message.payload)
    header = HEADER.pack(
        message.service_id,
        message.method_id,
        length,
        message.client_id,
        message.session_id,
        message.protocol_version,
        message.interface_version,
        int(message.message_type),
        int(message.return_code),
    )
    return header + message.payload


def decode_message(data: bytes) -> SomeIpMessage:
    if len(data) < HEADER_SIZE:
        raise ValueError("SOME/IP message shorter than header")
    (
        service_id,
        method_id,
        length,
        client_id,
        session_id,
        protocol_version,
        interface_version,
        message_type,
        return_code,
    ) = HEADER.unpack_from(data)
    if length < 8 or HEADER_SIZE - 8 + length > len(data):
        raise ValueError("SOME/IP length field inconsistent with datagram")
    payload = data[HEADER_SIZE : HEADER_SIZE - 8 + length]
    return SomeIpMessage(
        service_id=service_id,
        method_id=method_id,
        client_id=client_id,
        session_id=session_id,
        protocol_version=protocol_version,
        interface_version=interface_version,
        message_type=message_type,
        return_code=return_code,
        payload=payload,
    )


class SomeIpApplication:
    """UDP server hosting VehicleService plus the speed simulation."""

    def __init__(
        self,
        bind_host: str,
        port: int,
        vehicle_config: dict | None = None,
        dlt=None,
        persistency=None,
        health=None,
    ) -> None:
        vehicle_config = vehicle_config or {}
        self._bind_host = bind_host
        self._port = port
        self._dlt = dlt
        self._persistency = persistency
        self._health = health
        self._speed = float(vehicle_config.get("initial_speed_kmh", 0.0))
        self._cruise_target = float(
            vehicle_config.get("initial_cruise_target_kmh", 0.0)
        )
        self._odometer = float(
            vehicle_config.get("initial_odometer_km", 0.0)
        )
        self._lock = threading.Lock()
        self._subscribers: set[tuple[str, int]] = set()
        self._socket: socket.socket | None = None
        self._send_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._threads: list[threading.Thread] = []

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        if self._persistency:
            self._cruise_target = float(
                self._persistency.get(
                    "cruise_target_kmh", self._cruise_target
                )
            )
            self._odometer = float(
                self._persistency.get("odometer_km", self._odometer)
            )
        self._stop_event.clear()
        self._bind_socket()
        for target, name in (
            (self._receive_loop, "someip-rx"),
            (self._simulation_loop, "vehicle-sim"),
        ):
            thread = threading.Thread(target=target, name=name, daemon=True)
            thread.start()
            self._threads.append(thread)
        if self._health:
            self._health.supervise("someip_application", deadline_s=5.0)
        self._log(
            f"VehicleService 0x{SERVICE_ID:04X} listening on "
            f"udp/{self._port}"
        )

    def stop(self) -> None:
        self._stop_event.set()
        if self._socket:
            self._socket.close()
            self._socket = None
        for thread in self._threads:
            thread.join(timeout=2)
        self._threads.clear()
        if self._persistency:
            self._persistency.set("odometer_km", self._odometer)

    # -- subscriptions (wired from SOME/IP-SD) ------------------------------
    def add_subscriber(self, address: tuple[str, int]) -> None:
        with self._lock:
            self._subscribers.add(address)
        self._log(f"event subscriber added: {address[0]}:{address[1]}")
        self._notify_speed(addresses=[address])

    def remove_subscriber(self, address: tuple[str, int]) -> None:
        with self._lock:
            self._subscribers.discard(address)

    # -- vehicle state --------------------------------------------------------
    @property
    def speed_kmh(self) -> float:
        with self._lock:
            return self._speed

    def set_cruise_target(self, target_kmh: float) -> float:
        with self._lock:
            self._cruise_target = target_kmh
        if self._persistency:
            self._persistency.set("cruise_target_kmh", target_kmh)
        self._log(f"cruise target set to {target_kmh:.1f} km/h")
        return target_kmh

    # -- networking -------------------------------------------------------------
    def _bind_socket(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self._bind_host, self._port))
        sock.settimeout(0.2)
        old, self._socket = self._socket, sock
        if old is not None:
            old.close()

    def _receive_loop(self) -> None:
        while not self._stop_event.is_set():
            sock = self._socket
            if sock is None:
                break
            try:
                data, address = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                if self._stop_event.is_set():
                    break
                continue  # socket was rebound after a fallback send
            try:
                message = decode_message(data)
            except ValueError as exc:
                self._log(f"malformed SOME/IP datagram dropped: {exc}")
                continue
            response = self._handle(message)
            if response is not None:
                self._send_datagram(encode_message(response), address)

    def _send_datagram(
        self, data: bytes, address: tuple[str, int]
    ) -> None:
        """Send a UDP datagram, preserving our source port.

        Some sandboxed environments block unconnected ``sendto``; fall
        back to a briefly connected socket (same source port) there.
        """
        if not self._socket:
            return
        with self._send_lock:
            try:
                used_fallback = send_datagram(
                    self._socket, data, address
                )
            except OSError as exc:
                self._log(f"UDP send to {address} failed: {exc}")
                return
            if used_fallback and not self._stop_event.is_set():
                self._bind_socket()

    def _handle(self, message: SomeIpMessage) -> SomeIpMessage | None:
        def reply(
            message_type: MessageType,
            return_code: ReturnCode,
            payload: bytes = b"",
        ) -> SomeIpMessage:
            return SomeIpMessage(
                service_id=message.service_id,
                method_id=message.method_id,
                client_id=message.client_id,
                session_id=message.session_id,
                message_type=message_type,
                return_code=return_code,
                payload=payload,
            )

        if message.protocol_version != PROTOCOL_VERSION:
            return reply(
                MessageType.ERROR, ReturnCode.E_WRONG_PROTOCOL_VERSION
            )
        if message.service_id != SERVICE_ID:
            return reply(MessageType.ERROR, ReturnCode.E_UNKNOWN_SERVICE)
        if message.message_type not in (
            MessageType.REQUEST,
            MessageType.REQUEST_NO_RETURN,
        ):
            return None

        if message.method_id == METHOD_GET_SPEED:
            payload = struct.pack(">f", self.speed_kmh)
        elif message.method_id == METHOD_SET_CRUISE_TARGET:
            if len(message.payload) != 4:
                return reply(
                    MessageType.ERROR, ReturnCode.E_MALFORMED_MESSAGE
                )
            (target,) = struct.unpack(">f", message.payload)
            if not 0.0 <= target <= 250.0:
                return reply(MessageType.ERROR, ReturnCode.E_NOT_OK)
            payload = struct.pack(">f", self.set_cruise_target(target))
        elif message.method_id == METHOD_GET_ODOMETER:
            with self._lock:
                payload = struct.pack(">d", self._odometer)
        else:
            return reply(MessageType.ERROR, ReturnCode.E_UNKNOWN_METHOD)

        if message.message_type == MessageType.REQUEST_NO_RETURN:
            return None
        return reply(MessageType.RESPONSE, ReturnCode.E_OK, payload)

    def _simulation_loop(self) -> None:
        last_notified: float | None = None
        while not self._stop_event.wait(0.2):
            if self._health:
                self._health.heartbeat("someip_application")
            with self._lock:
                delta = self._cruise_target - self._speed
                step = max(-2.0, min(2.0, delta))
                self._speed = max(0.0, self._speed + step)
                self._odometer += self._speed * (0.2 / 3600.0)
                speed = self._speed
            if last_notified is None or abs(speed - last_notified) >= 0.5:
                last_notified = speed
                self._notify_speed()

    def _notify_speed(
        self, addresses: list[tuple[str, int]] | None = None
    ) -> None:
        if not self._socket:
            return
        if addresses is None:
            with self._lock:
                addresses = list(self._subscribers)
        if not addresses:
            return
        notification = SomeIpMessage(
            service_id=SERVICE_ID,
            method_id=EVENT_SPEED_CHANGED,
            client_id=0,
            session_id=0,
            message_type=MessageType.NOTIFICATION,
            return_code=ReturnCode.E_OK,
            payload=struct.pack(">f", self.speed_kmh),
        )
        data = encode_message(notification)
        for address in addresses:
            self._send_datagram(data, address)

    def _log(self, message: str) -> None:
        if self._dlt:
            self._dlt.info("SOME", message)
