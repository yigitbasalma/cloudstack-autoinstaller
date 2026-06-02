"""
Input validation functions
"""

import ipaddress
import re


def validate_prefix(value: str) -> bool:
    """Validate network prefix (CIDR notation)"""
    try:
        prefix = int(value)
        return 1 <= prefix <= 32
    except ValueError:
        return False


def validate_ip(value: str) -> bool:
    """Validate IPv4 address"""
    parts = value.split('.')
    if len(parts) != 4:
        return False
    try:
        return all(0 <= int(part) <= 255 for part in parts)
    except ValueError:
        return False


def validate_netmask(value: str) -> bool:
    """Validate netmask (e.g., 255.255.255.0)"""
    if not validate_ip(value):
        return False
    
    # Valid netmasks in binary must be continuous 1s followed by continuous 0s
    parts = value.split('.')
    try:
        binary = ''.join([bin(int(part))[2:].zfill(8) for part in parts])
        # Check if it's a valid netmask pattern (1s followed by 0s)
        return '01' not in binary
    except ValueError:
        return False


def validate_cidr(value: str) -> bool:
    """Validate IP with CIDR (e.g., 192.168.1.10/24)"""
    if '/' not in value:
        return False
    parts = value.split('/')
    if len(parts) != 2:
        return False
    ip, mask = parts
    try:
        return validate_ip(ip) and 0 <= int(mask) <= 32
    except ValueError:
        return False


def validate_disk(value: str) -> bool:
    """Validate disk name (e.g., sda, nvme0n1)"""
    return bool(re.match(r'^[a-z]+[0-9]*[a-z]*[0-9]*$', value))


def validate_not_empty(value: str) -> bool:
    """Validate non-empty string"""
    return len(value.strip()) > 0


def validate_ip_in_subnet(ip: str, cidr: str) -> bool:
    """Check if an IP address falls within a CIDR network.

    Args:
        ip: IPv4 address (e.g., "10.0.0.5")
        cidr: Network in CIDR notation (e.g., "10.0.0.0/24")

    Returns:
        True if the IP is within the network, False otherwise.
    """
    try:
        return ipaddress.IPv4Address(ip) in ipaddress.IPv4Network(cidr, strict=False)
    except (ipaddress.AddressValueError, ipaddress.NetmaskValueError, ValueError):
        return False


def validate_same_subnet(ip1_cidr: str, ip2: str) -> bool:
    """Check if two IPs are in the same subnet.

    Args:
        ip1_cidr: IP with CIDR (e.g., "192.168.1.5/24")
        ip2: Plain IPv4 address (e.g., "192.168.1.1")

    Returns:
        True if both IPs are in the same subnet, False otherwise.
    """
    try:
        network = ipaddress.IPv4Network(ip1_cidr, strict=False)
        return ipaddress.IPv4Address(ip2) in network
    except (ipaddress.AddressValueError, ipaddress.NetmaskValueError, ValueError):
        return False


def validate_nfs_path(value: str) -> bool:
    """Validate NFS export path.

    Must be an absolute path (starts with ``/``) and contain only
    alphanumeric characters, hyphens, underscores, and slashes.
    """
    if not value or not value.startswith("/"):
        return False
    import re
    return bool(re.match(r'^/[a-zA-Z0-9/_-]+$', value))


VALID_STORAGE_BACKENDS = {"ceph", "local", "nfs"}


def validate_storage_config(config: dict) -> bool:
    """Validate storage backend configuration.

    Checks that ``storage_backend`` is one of the allowed values and, when
    NFS is selected, that ``nfs_server_ip`` is present and is a valid IPv4
    address.  For "ceph" or "local" backends the config is valid regardless
    of whether ``nfs_server_ip`` is present.

    Args:
        config: Configuration dictionary containing at least
            ``storage_backend`` and optionally ``nfs_server_ip``.

    Returns:
        True if the configuration is valid, False otherwise.
    """
    backend = config.get("storage_backend")
    if backend not in VALID_STORAGE_BACKENDS:
        return False

    if backend == "nfs":
        nfs_ip = config.get("nfs_server_ip")
        if not nfs_ip or not isinstance(nfs_ip, str):
            return False
        if not validate_ip(nfs_ip):
            return False

    return True


def validate_domain(value: str) -> bool:
    """Validate domain name per RFC 1035 rules.

    Rules:
    - Labels separated by dots
    - Each label: alphanumeric + hyphens only
    - No leading/trailing hyphens per label
    - Total length <= 253 characters
    - Each label <= 63 characters
    - No empty labels (no consecutive dots)

    Args:
        value: Domain name string to validate.

    Returns:
        True for valid domains, False otherwise.
    """
    if not value or len(value) > 253:
        return False

    labels = value.split('.')

    # No empty labels (consecutive dots or leading/trailing dots)
    if any(len(label) == 0 for label in labels):
        return False

    for label in labels:
        # Each label must be 1-63 characters
        if len(label) > 63:
            return False
        # Each label must contain only alphanumeric + hyphens
        if not re.match(r'^[a-zA-Z0-9-]+$', label):
            return False
        # No leading or trailing hyphens
        if label.startswith('-') or label.endswith('-'):
            return False

    return True


def validate_hostname(value: str) -> bool:
    """Validate hostname (single label, no dots).

    Rules:
    - Alphanumeric + hyphens only
    - No leading/trailing hyphens
    - Length 1-63 characters

    Args:
        value: Hostname string to validate.

    Returns:
        True for valid hostnames, False otherwise.
    """
    if not value or len(value) > 63:
        return False
    # Must contain only alphanumeric + hyphens
    if not re.match(r'^[a-zA-Z0-9-]+$', value):
        return False
    # No leading or trailing hyphens
    if value.startswith('-') or value.endswith('-'):
        return False
    return True
