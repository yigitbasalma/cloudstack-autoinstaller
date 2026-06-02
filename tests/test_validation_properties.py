# Feature: hypervisor-node-onboarding, Property 4: IP and CIDR validation correctness
"""
Property-based test: For any string, validate_ip returns true iff the string
is a valid IPv4 address (four dot-separated octets 0-255). For any string,
validate_cidr returns true iff the string is a valid IPv4/prefix format.

Validates: Requirements 4.1, 4.3, 4.4
"""

import importlib
import importlib.util
import os
import sys

from hypothesis import given, settings
from hypothesis import strategies as st

# Direct import from tui/src/validation.py to avoid namespace conflicts
# when both tui/src and vcontroller/src are on sys.path
_validation_path = os.path.join(os.path.dirname(__file__), "..", "tui", "src", "validation.py")
_spec = importlib.util.spec_from_file_location("tui_validation", _validation_path)
_validation_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_validation_mod)

validate_ip = _validation_mod.validate_ip
validate_cidr = _validation_mod.validate_cidr
validate_ip_in_subnet = _validation_mod.validate_ip_in_subnet
validate_same_subnet = _validation_mod.validate_same_subnet


# --- Reference oracles ---

def reference_validate_ip(value: str) -> bool:
    """Reference oracle for validate_ip.

    A string is valid if it has exactly 4 dot-separated parts,
    each parseable as an integer in [0, 255].
    Note: leading zeros are accepted (matching validate_ip behavior).
    """
    parts = value.split('.')
    if len(parts) != 4:
        return False
    try:
        return all(0 <= int(part) <= 255 for part in parts)
    except ValueError:
        return False


def reference_validate_cidr(value: str) -> bool:
    """Reference oracle for validate_cidr.

    A string is valid CIDR if it contains exactly one '/',
    the part before is a valid IP (per reference_validate_ip),
    and the part after is an integer in [0, 32].
    """
    if '/' not in value:
        return False
    parts = value.split('/')
    if len(parts) != 2:
        return False
    ip_part, mask_part = parts
    try:
        return reference_validate_ip(ip_part) and 0 <= int(mask_part) <= 32
    except ValueError:
        return False


# --- Hypothesis strategies ---

# Generate known-valid IPv4 addresses: 4 random octets joined by dots
valid_ipv4 = st.tuples(
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}")

# Generate known-valid CIDR: valid IP + "/" + prefix 0-32
valid_cidr = st.tuples(
    valid_ipv4,
    st.integers(min_value=0, max_value=32),
).map(lambda t: f"{t[0]}/{t[1]}")

# Random text strings that may or may not be valid IPs/CIDRs
# Mix of printable ASCII to get good coverage of edge cases
random_text = st.text(
    alphabet=st.characters(whitelist_categories=("L", "N", "P", "S"),
                           whitelist_characters="./",
                           max_codepoint=127),
    min_size=0,
    max_size=30,
)

# Strings biased toward IP-like patterns for better edge case coverage
ip_like_text = st.one_of(
    random_text,
    valid_ipv4,
    # Partial IPs (wrong number of octets)
    st.tuples(
        st.integers(min_value=0, max_value=255),
        st.integers(min_value=0, max_value=255),
    ).map(lambda t: f"{t[0]}.{t[1]}"),
    # Octets out of range
    st.tuples(
        st.integers(min_value=-999, max_value=999),
        st.integers(min_value=-999, max_value=999),
        st.integers(min_value=-999, max_value=999),
        st.integers(min_value=-999, max_value=999),
    ).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}"),
    # Leading zeros
    st.just("01.02.03.04"),
    st.just("0.0.0.0"),
    st.just("255.255.255.255"),
)

cidr_like_text = st.one_of(
    random_text,
    valid_cidr,
    # IP without prefix
    valid_ipv4,
    # IP with out-of-range prefix
    st.tuples(valid_ipv4, st.integers(min_value=-10, max_value=50)).map(
        lambda t: f"{t[0]}/{t[1]}"
    ),
    # Multiple slashes
    st.tuples(valid_ipv4, st.integers(min_value=0, max_value=32)).map(
        lambda t: f"{t[0]}/{t[1]}/extra"
    ),
)


# --- Property tests ---


@given(ip=valid_ipv4)
@settings(max_examples=25)
def test_property4_valid_ips_accepted(ip):
    """
    **Validates: Requirements 4.1, 4.3, 4.4**

    For any known-valid IPv4 address (4 octets 0-255 joined by dots),
    validate_ip must return True.
    """
    assert validate_ip(ip) is True


@given(s=ip_like_text)
@settings(max_examples=50)
def test_property4_validate_ip_matches_oracle(s):
    """
    **Validates: Requirements 4.1, 4.3, 4.4**

    For any random string, validate_ip returns the same result as the
    reference oracle.
    """
    assert validate_ip(s) == reference_validate_ip(s), (
        f"validate_ip({s!r}) = {validate_ip(s)}, "
        f"oracle = {reference_validate_ip(s)}"
    )


@given(cidr=valid_cidr)
@settings(max_examples=25)
def test_property4_valid_cidrs_accepted(cidr):
    """
    **Validates: Requirements 4.1, 4.3, 4.4**

    For any known-valid CIDR (valid IP + "/" + prefix 0-32),
    validate_cidr must return True.
    """
    assert validate_cidr(cidr) is True


@given(s=cidr_like_text)
@settings(max_examples=50)
def test_property4_validate_cidr_matches_oracle(s):
    """
    **Validates: Requirements 4.1, 4.3, 4.4**

    For any random string, validate_cidr returns the same result as the
    reference oracle.
    """
    assert validate_cidr(s) == reference_validate_cidr(s), (
        f"validate_cidr({s!r}) = {validate_cidr(s)}, "
        f"oracle = {reference_validate_cidr(s)}"
    )


# Feature: hypervisor-node-onboarding, Property 5: Subnet membership validation

import ipaddress


@given(
    ip=valid_ipv4,
    cidr=valid_cidr,
)
@settings(max_examples=25)
def test_property5_subnet_membership(ip, cidr):
    """
    **Validates: Requirements 4.2**

    For any valid IPv4 address and valid CIDR network,
    validate_ip_in_subnet(ip, cidr) returns True iff the IP falls
    within the network defined by the CIDR, matching the stdlib oracle.
    """
    expected = ipaddress.IPv4Address(ip) in ipaddress.IPv4Network(cidr, strict=False)
    result = validate_ip_in_subnet(ip, cidr)
    assert result == expected, (
        f"validate_ip_in_subnet({ip!r}, {cidr!r}) = {result}, "
        f"expected {expected}"
    )


# Feature: hypervisor-node-onboarding, Property 6: Same-subnet validation


@given(
    ip_cidr=valid_cidr,
    gateway=valid_ipv4,
)
@settings(max_examples=25)
def test_property6_same_subnet(ip_cidr, gateway):
    """
    **Validates: Requirements 4.5**

    For any valid IP with CIDR and a valid gateway IP,
    validate_same_subnet(ip_cidr, gateway) returns True iff the gateway
    falls within the network defined by the CIDR prefix, matching the
    ipaddress stdlib computation.
    """
    expected = ipaddress.IPv4Address(gateway) in ipaddress.IPv4Network(ip_cidr, strict=False)
    result = validate_same_subnet(ip_cidr, gateway)
    assert result == expected, (
        f"validate_same_subnet({ip_cidr!r}, {gateway!r}) = {result}, "
        f"expected {expected}"
    )
