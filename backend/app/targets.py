"""Only administrators configure destinations; clients select an opaque target ID."""
import ipaddress
import json
import os
import socket
from urllib.parse import urlsplit


def configured_targets():
    values = json.loads(os.getenv("QA_TARGETS", "{}"))
    if not isinstance(values, dict) or len(values) > 20:
        raise ValueError("QA_TARGETS must be an object with at most 20 target IDs.")
    result = {}
    for name, url in values.items():
        if not isinstance(name, str) or not name or not isinstance(url, str):
            raise ValueError("Target IDs and URLs must be strings.")
        if any(character.isspace() for character in url):
            raise ValueError("Target URLs cannot contain whitespace.")
        parsed = urlsplit(url)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username
                or parsed.password or parsed.query or parsed.fragment or parsed.path not in {"", "/"}):
            raise ValueError("Targets must be HTTP(S) origins without credentials, paths, queries or fragments.")
        result[name] = url.rstrip("/")
    return result


def pin_target(url):
    parsed = urlsplit(url)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    addresses = sorted({item[4][0] for item in socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)})
    allow_private = os.getenv("QA_ALLOW_PRIVATE_TARGETS") == "1"
    if not addresses or any(not ipaddress.ip_address(address).is_global for address in addresses) and not allow_private:
        raise ValueError("Non-public target addresses require administrator opt-in QA_ALLOW_PRIVATE_TARGETS=1.")
    if any(address in {"100.100.100.200", "168.63.129.16", "fd00:ec2::254"}
           or ipaddress.ip_address(address).is_link_local or ipaddress.ip_address(address).is_multicast
           or ipaddress.ip_address(address).is_unspecified for address in addresses):
        raise ValueError("Link-local, multicast and unspecified addresses are never allowed.")
    return {"origin": url, "address": addresses[0]}


def target_credentials(target_id):
    configuration = json.loads(os.getenv("QA_TARGET_AUTH", "{}"))
    if not isinstance(configuration, dict):
        raise ValueError("QA_TARGET_AUTH must be an object.")
    headers = configuration.get(target_id, {})
    if not isinstance(headers, dict) or any(
        name not in {"Authorization", "X-API-Key"} or not isinstance(value, str)
        or len(value) > 4096 or any(char in value for char in "\r\n")
        for name, value in headers.items()
    ):
        raise ValueError("Only bounded Authorization and X-API-Key credentials are supported.")
    return headers
