import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit


class DestinationValidationError(ValueError):
    """A destination is not permitted for outbound monitoring."""


@dataclass(frozen=True)
class ValidatedDestination:
    url: str
    hostname: str
    port: int
    address: str


def canonicalize_hostname(hostname: str) -> str:
    """Normalize FQDN casing and trailing DNS root dot consistently."""
    return hostname.rstrip(".").lower()


def validate_destination(url: str) -> ValidatedDestination:
    """Resolve and validate one destination before a connection is made.

    The returned address must be used by the pinned transport. This prevents a
    second DNS lookup between validation and connection (DNS rebinding).
    """
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"}:
        raise DestinationValidationError("Only HTTP and HTTPS destinations are supported")
    if parsed.username or parsed.password:
        raise DestinationValidationError("URLs must not embed credentials")
    if not parsed.hostname:
        raise DestinationValidationError("Destination hostname is required")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise DestinationValidationError("Destination port is invalid") from exc
    if not 1 <= port <= 65535:
        raise DestinationValidationError("Destination port is invalid")

    hostname = canonicalize_hostname(parsed.hostname)
    if not hostname:
        raise DestinationValidationError("Destination hostname is required")
    try:
        literal = ipaddress.ip_address(hostname)
        addresses = [str(literal)]
    except ValueError:
        try:
            records = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise DestinationValidationError("Destination DNS resolution failed") from exc
        addresses = list(dict.fromkeys(record[4][0] for record in records))

    if not addresses:
        raise DestinationValidationError("Destination DNS resolution returned no addresses")
    for address in addresses:
        ip = ipaddress.ip_address(address)
        # is_global rejects loopback, private, link-local, multicast,
        # unspecified, documentation, carrier-grade NAT, and reserved blocks.
        if not ip.is_global:
            raise DestinationValidationError("Destination resolves to a non-public address")
    return ValidatedDestination(url=url, hostname=hostname, port=port, address=addresses[0])
