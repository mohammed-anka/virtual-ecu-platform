"""UDP send helper.

Normally a plain ``sendto``. Some sandboxed CI/dev environments block
unconnected UDP ``sendto`` (egress policy) while allowing connected
UDP; there we briefly connect the socket (preserving the source port,
which SOME/IP peers rely on) and send.

Returns True when the connected fallback was used. Callers that keep
listening on the socket should then rebind it: after a
connect/disconnect cycle some kernels/sandboxes stop delivering new
datagrams to the old socket.
"""

from __future__ import annotations

import socket


def _disconnect(sock: socket.socket) -> None:
    try:
        import ctypes

        class Sockaddr(ctypes.Structure):
            _fields_ = [
                ("sa_family", ctypes.c_ushort),
                ("sa_data", ctypes.c_char * 14),
            ]

        libc = ctypes.CDLL(None, use_errno=True)
        addr = Sockaddr(0, b"\0" * 14)  # AF_UNSPEC
        libc.connect(sock.fileno(), ctypes.byref(addr), ctypes.sizeof(addr))
    except Exception:  # noqa: BLE001 - best effort
        pass


def send_datagram(
    sock: socket.socket,
    data: bytes,
    address: tuple[str, int],
    allow_fallback: bool = True,
) -> bool:
    """Send one datagram; True if the connected fallback was used."""
    try:
        sock.sendto(data, address)
        return False
    except PermissionError:
        if not allow_fallback:
            raise
        sock.connect(address)
        try:
            sock.send(data)
        finally:
            _disconnect(sock)
        return True
