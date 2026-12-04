"""Rate-limit identity from the client address resolved by the ASGI server."""

from ipaddress import IPv4Address, ip_address, ip_network

from fastapi import Request


def client_identity(request: Request) -> str:
    if request.client is None:
        return "unknown"
    try:
        address = ip_address(request.client.host)
    except ValueError:
        return "unknown"
    if isinstance(address, IPv4Address):
        return str(address)
    if address.ipv4_mapped is not None:
        return str(address.ipv4_mapped)
    return ip_network((address, 64), strict=False).with_prefixlen
