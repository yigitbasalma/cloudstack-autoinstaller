# Feature: nfs-storage-backend, Property 2: NFS server IP validation
"""
Property-based test: NFS server IP validation.

For any string input, validate_ip() should return True if and only if the
string is a valid IPv4 dotted-quad address (four octets 0-255).

The validate_ip implementation accepts leading zeros (e.g., "01.02.03.04")
because it uses int() parsing. The reference oracle matches this behavior.

**Validates: Requirements 1.3, 1.4**
"""

import os
import sys
import importlib.util

from hypothesis import given, settings
from hypothesis import strategies as st

# Add tui to sys.path so the import works
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'tui'))

# Direct import from tui/src/validation.py to avoid namespace conflicts
_validation_path = os.path.join(
    os.path.dirname(__file__), "..", "tui", "src", "validation.py"
)
_spec = importlib.util.spec_from_file_location("tui_validation_nfs", _validation_path)
_validation_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_validation_mod)

validate_ip = _validation_mod.validate_ip


# --- Reference oracle ---

def reference_validate_ip(value: str) -> bool:
    """Reference oracle matching validate_ip behavior.

    Returns True iff the string has exactly 4 dot-separated parts and each
    part is an integer in [0, 255].  Uses int() parsing, so leading zeros
    are accepted (matching the real implementation).
    """
    parts = value.split(".")
    if len(parts) != 4:
        return False
    try:
        return all(0 <= int(part) <= 255 for part in parts)
    except ValueError:
        return False


# --- Hypothesis strategies ---

# Valid IPv4: 4 random octets joined by dots
valid_ipv4 = st.tuples(
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}")

# Random strings covering edge cases: empty, whitespace, partial IPs, IPv6, etc.
random_ip_strings = st.one_of(
    # Empty string
    st.just(""),
    # Whitespace
    st.just(" "),
    st.just("  \t  "),
    # Partial IPs (too few octets)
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
    # IPv6-like strings
    st.just("::1"),
    st.just("fe80::1"),
    st.just("2001:db8::1"),
    # Out-of-range octets
    st.tuples(
        st.integers(-999, 999),
        st.integers(-999, 999),
        st.integers(-999, 999),
        st.integers(-999, 999),
    ).filter(lambda t: any(v < 0 or v > 255 for v in t))
     .map(lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}"),
    # Non-numeric parts
    st.just("abc.def.ghi.jkl"),
    st.just("1.2.3.abc"),
    # Valid IPv4 (mixed in)
    valid_ipv4,
    # Arbitrary short text
    st.text(
        alphabet=st.characters(
            whitelist_categories=("L", "N", "P", "S"),
            whitelist_characters=".:/",
            max_codepoint=127,
        ),
        min_size=0,
        max_size=30,
    ),
)


# --- Property test ---

@given(s=random_ip_strings)
@settings(max_examples=100)
def test_property2_nfs_ip_validation(s):
    """
    **Validates: Requirements 1.3, 1.4**

    For any string, validate_ip returns True if and only if the string
    consists of exactly 4 dot-separated parts where each part is an
    integer in [0, 255], matching the reference oracle.
    """
    result = validate_ip(s)
    expected = reference_validate_ip(s)
    assert result == expected, (
        f"validate_ip({s!r}) = {result}, oracle = {expected}"
    )
