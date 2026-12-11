"""Wake-on-LAN UDP magic packet broadcaster for waking the LAN 4080 PC (Issue #9)."""

from __future__ import annotations

import re
import socket

_MAC_CLEAN_RE = re.compile(r"^[0-9A-Fa-f]{12}$")


def build_wol_magic_packet(mac_address: str) -> bytes:
    """Construct the standard 102-byte Wake-on-LAN magic packet (6x 0xFF + 16x MAC)."""
    cleaned = re.sub(r"[:\-\s.]", "", (mac_address or "").strip())
    if not _MAC_CLEAN_RE.match(cleaned) or cleaned == "000000000000":
        raise ValueError(f"Invalid MAC address for Wake-on-LAN: {mac_address!r}")
    mac_bytes = bytes.fromhex(cleaned)
    return b"\xff" * 6 + mac_bytes * 16


def send_wol_packet(
    mac_address: str,
    broadcast_ip: str = "255.255.255.255",
    port: int = 9,
) -> bytes:
    """Send a UDP broadcast Wake-on-LAN magic packet across the home LAN."""
    packet = build_wol_magic_packet(mac_address)
    target_ip = (broadcast_ip or "255.255.255.255").strip()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.sendto(packet, (target_ip, port))
    return packet
