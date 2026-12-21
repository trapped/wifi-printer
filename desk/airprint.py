"""Build a single, optional AirPrint destination from deployment settings."""

import ipaddress
import plistlib
import re
from dataclasses import dataclass
from uuid import NAMESPACE_DNS, UUID, uuid5

from driver.ipp import QUEUE


@dataclass(frozen=True)
class Profile:
    address: str
    data: bytes


def profile(settings):
    """Keep installed profile identities stable even if the relay moves."""
    address = settings.get("AIRPRINT_RELAY_IP")
    identifier = settings.get("AIRPRINT_PROFILE_ID")
    outer = settings.get("AIRPRINT_PROFILE_UUID")
    inner = settings.get("AIRPRINT_PAYLOAD_UUID")
    if not any((address, identifier, outer, inner)):
        return None
    if not address or not identifier:
        raise ValueError("Set both AIRPRINT_RELAY_IP and AIRPRINT_PROFILE_ID")
    ip = ipaddress.IPv4Address(address)
    if not any(
        ip in ipaddress.IPv4Network(block)
        for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
    ):
        raise ValueError("AIRPRINT_RELAY_IP must be a private IPv4 address")
    if (
        len(identifier) > 240
        or "." not in identifier
        or any(
            not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in identifier.split(".")
        )
    ):
        raise ValueError("Use a lowercase reverse DNS name for AIRPRINT_PROFILE_ID")
    payload_id = identifier + ".airprint"
    if bool(outer) != bool(inner):
        raise ValueError("Override both AirPrint UUIDs together")
    outer_uuid = UUID(outer) if outer else uuid5(NAMESPACE_DNS, identifier)
    inner_uuid = UUID(inner) if inner else uuid5(NAMESPACE_DNS, payload_id)
    if inner_uuid == outer_uuid or not outer_uuid.int or not inner_uuid.int:
        raise ValueError("Use two distinct, nonzero AirPrint UUIDs")
    payload = {
        "PayloadType": "com.apple.airprint",
        "PayloadVersion": 1,
        "PayloadIdentifier": payload_id,
        "PayloadUUID": str(inner_uuid).upper(),
        "PayloadDisplayName": "Samsung Xpress M2026",
        "AirPrint": [{"IPAddress": address, "ResourcePath": QUEUE.lstrip("/")}],
    }
    doc = {
        "PayloadType": "Configuration",
        "PayloadVersion": 1,
        "PayloadIdentifier": identifier,
        "PayloadUUID": str(outer_uuid).upper(),
        "PayloadDisplayName": "Samsung Xpress M2026 over WireGuard",
        "PayloadDescription": (
            f"Adds one AirPrint destination at {address}. "
            "Connect the home WireGuard VPN before printing to this address."
        ),
        "PayloadContent": [payload],
    }
    return Profile(address, plistlib.dumps(doc, sort_keys=False))
