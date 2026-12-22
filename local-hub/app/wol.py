"""Wake-on-LAN UDP magic packet broadcaster for waking the LAN 4080 PC (Issue #9, #82)."""

from __future__ import annotations

import ipaddress
import re
import socket
from urllib.parse import urlparse

_MAC_CLEAN_RE = re.compile(r"^[0-9A-Fa-f]{12}$")
_ZERO_MAC = "000000000000"


def _clean_mac(mac_address: str) -> str:
    return re.sub(r"[:\-\s.]", "", (mac_address or "").strip())


def is_configured_mac(mac_address: str) -> bool:
    """Return True iff mac_address is a valid non-zero 48-bit MAC address."""
    cleaned = _clean_mac(mac_address)
    return bool(_MAC_CLEAN_RE.match(cleaned)) and cleaned != _ZERO_MAC


def build_wol_magic_packet(mac_address: str) -> bytes:
    """Construct the standard 102-byte Wake-on-LAN magic packet (6x 0xFF + 16x MAC)."""
    cleaned = _clean_mac(mac_address)
    if not _MAC_CLEAN_RE.match(cleaned) or cleaned == _ZERO_MAC:
        raise ValueError(f"Invalid MAC address for Wake-on-LAN: {mac_address!r}")
    mac_bytes = bytes.fromhex(cleaned)
    return b"\xff" * 6 + mac_bytes * 16


def derive_subnet_broadcast(worker_url: str) -> str | None:
    """Derive a directed /24 subnet broadcast IPv4 address from worker_url when possible."""
    raw = (worker_url or "").strip()
    if not raw:
        return None
    parsed = urlparse(raw if "://" in raw else f"//{raw}")
    host = (parsed.hostname or "").strip()
    if not host:
        return None
    try:
        addr = ipaddress.IPv4Address(host)
    except ipaddress.AddressValueError:
        return None
    if addr.is_loopback or addr.is_unspecified or addr.is_multicast:
        return None
    octets = host.split(".")
    return f"{octets[0]}.{octets[1]}.{octets[2]}.255"


def resolve_wol_targets(broadcast_ip: str = "255.255.255.255", worker_url: str = "") -> list[str]:
    """Return deduplicated broadcast targets (configured IP + derived subnet broadcast)."""
    targets: list[str] = []
    for candidate in (
        (broadcast_ip or "").strip() or "255.255.255.255",
        derive_subnet_broadcast(worker_url) or "",
    ):
        if candidate and candidate not in targets:
            targets.append(candidate)
    return targets or ["255.255.255.255"]


def send_wol_packet(
    mac_address: str,
    broadcast_ip: str = "255.255.255.255",
    port: int = 9,
    *,
    ports: tuple[int, ...] | None = None,
    worker_url: str = "",
    repeat: int = 3,
) -> bytes:
    """Send UDP Wake-on-LAN magic packet bursts across target broadcasts and ports (#82)."""
    packet = build_wol_magic_packet(mac_address)
    targets = resolve_wol_targets(broadcast_ip, worker_url=worker_url)
    target_ports: tuple[int, ...]
    if ports is not None:
        target_ports = ports
    elif port == 9:
        target_ports = (9, 7)
    else:
        target_ports = (port,)

    sent = 0
    last_error: OSError | None = None
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for _ in range(max(1, int(repeat))):
            for target_ip in targets:
                for dst_port in target_ports:
                    try:
                        sock.sendto(packet, (target_ip, dst_port))
                        sent += 1
                    except OSError as exc:
                        last_error = exc
    if sent == 0 and last_error is not None:
        raise last_error
    return packet
