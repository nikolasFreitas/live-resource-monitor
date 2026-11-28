"""Address rules for the monitor. Standard library only, pure Python, no I/O.

validate_game_server is the one check for a match-server address. netmon.py re-exports it, and app.py and the demo
import it from here, so the real and the demo modes refuse the same addresses with the same messages.
"""

import ipaddress

_THIS_NETWORK = ipaddress.IPv4Network("0.0.0.0/8")
_BROADCAST = ipaddress.IPv4Address("255.255.255.255")


def validate_game_server(ip: str) -> str:
    """Return the normalised dotted IPv4 address, or raise ValueError.

    Private addresses are allowed (LAN games). Host names, IPv6, loopback, multicast,
    unspecified, link-local, reserved and broadcast addresses are refused.
    """
    if not isinstance(ip, str):
        raise ValueError("game server must be a str")
    text = ip.strip()
    try:
        address = ipaddress.IPv4Address(text)
    except ValueError as exc:
        raise ValueError(f"not a dotted IPv4 address: {text!r}") from exc
    if (
        address.is_unspecified
        or address in _THIS_NETWORK
        or address.is_loopback
        or address.is_multicast
        or address.is_link_local
        or address.is_reserved
        or address == _BROADCAST
    ):
        raise ValueError(f"unusable game server address: {address}")
    return str(address)
