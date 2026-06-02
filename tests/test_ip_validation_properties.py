# Feature: tui-enable-ha, Property 4: IP validation correctness
"""
Property-based test for IP validation correctness.

For any string, validate_ip() should return True if and only if the string
consists of exactly 4 dot-separated decimal octets each in the range 0-255.

Validates: Requirements 3.1
"""

import importlib
import importlib.util
import os

from hypothesis import given, settings
from hypothesis import strategies as st

# Direct import from tui/src/validation.py to avoid namespace conflicts
_validation_path = os.path.join(
    os.path.dirname(__file__), "..", "tui", "src", "validation.py"
)
_spec = importlib.util.spec_from_file_location("tui_validation_ha", _validation_path)
_validation_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_validation_mod)

validate_ip = _validation_mod.validate_ip


# --- Reference oracle ---

def reference_validate_ip(value: str) -> bool:
    """Reference oracle: True iff exactly 4 dot-separated parts, each int in [0, 255]."""
    parts = value.split(".")
    if len(parts) != 4:
        return False
    try:
        return all(0 <= int(part) <= 255 for part in parts)
    except ValueError:
        return False


# --- Hypothesis strategies ---

# Known-valid IPv4: 4 random octets joined by dots
valid_ipv4 = st.tuples(
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}")

# Invalid IPs: wrong number of octets
wrong_octet_count = st.one_of(
    # Too few octets
    st.tuples(
        st.integers(0, 255),
        st.integers(0, 255),
    ).map(lambda t: f"{t[0]}.{t[1]}"),
    st.tuples(
        st.integers(0, 255),
        st.integers(0, 255),
        st.integers(0, 255),
    ).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}"),
    # Too many octets
    st.tuples(
        st.integers(0, 255),
        st.integers(0, 255),
        st.integers(0, 255),
        st.integers(0, 255),
        st.integers(0, 255),
    ).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}.{t[4]}"),
)

# Invalid IPs: octets out of range
out_of_range_octets = st.tuples(
    st.integers(-999, 999),
    st.integers(-999, 999),
    st.integers(-999, 999),
    st.integers(-999, 999),
).filter(
    lambda t: any(v < 0 or v > 255 for v in t)
).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}")

# Mixed random text that may or may not look like IPs
ip_like_text = st.one_of(
    valid_ipv4,
    wrong_octet_count,
    out_of_range_octets,
    st.text(
        alphabet=st.characters(
            whitelist_categories=("L", "N", "P", "S"),
            whitelist_characters="./",
            max_codepoint=127,
        ),
        min_size=0,
        max_size=30,
    ),
    st.just(""),
    st.just("0.0.0.0"),
    st.just("255.255.255.255"),
    st.just("256.0.0.1"),
    st.just("abc.def.ghi.jkl"),
    st.just("1.2.3"),
    st.just("1.2.3.4.5"),
)


# --- Property tests ---


@given(ip=valid_ipv4)
@settings(max_examples=100)
def test_property4_valid_ips_always_accepted(ip):
    """
    **Validates: Requirements 3.1**

    For any known-valid IPv4 address (4 octets 0-255 joined by dots),
    validate_ip must return True.
    """
    assert validate_ip(ip) is True


@given(s=ip_like_text)
@settings(max_examples=100)
def test_property4_validate_ip_matches_oracle(s):
    """
    **Validates: Requirements 3.1**

    For any string, validate_ip returns True if and only if the string
    consists of exactly 4 dot-separated decimal octets each in [0, 255],
    matching the reference oracle.
    """
    result = validate_ip(s)
    expected = reference_validate_ip(s)
    assert result == expected, (
        f"validate_ip({s!r}) = {result}, oracle = {expected}"
    )


@given(s=wrong_octet_count)
@settings(max_examples=100)
def test_property4_wrong_octet_count_rejected(s):
    """
    **Validates: Requirements 3.1**

    For any string with fewer or more than 4 dot-separated parts,
    validate_ip must return False.
    """
    assert validate_ip(s) is False


@given(s=out_of_range_octets)
@settings(max_examples=100)
def test_property4_out_of_range_rejected(s):
    """
    **Validates: Requirements 3.1**

    For any string with 4 dot-separated integers where at least one
    is outside [0, 255], validate_ip must return False.
    """
    assert validate_ip(s) is False
