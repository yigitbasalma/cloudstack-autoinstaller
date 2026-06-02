# Feature: vcontroller-refactor, Property 1: Standalone IP resolution fallback chain
# Feature: vcontroller-refactor, Property 2: HA mode IP resolution
"""
Property-based tests for resolve_mysql_ip function.

Validates: Requirements 2.1, 2.2, 2.3, 2.4, 2.5
"""

import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))
for _k in list(sys.modules.keys()):
    if _k.startswith("src.") or _k == "src":
        sys.modules.pop(_k, None)

from hypothesis import given, settings
from hypothesis import strategies as st

from src.config import resolve_mysql_ip


# --- Hypothesis strategies ---

# Generate valid IPv4 octets
_octet = st.integers(min_value=0, max_value=255)

# Generate a valid dotted-quad IPv4 address string
ipv4_address = st.tuples(_octet, _octet, _octet, _octet).map(
    lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}"
)

# Non-localhost IPs: exclude 127.0.0.1 and "localhost" by generating IPs
# where the first octet is not 127 (simplification that avoids 127.x.x.x entirely)
non_localhost_ip = st.tuples(
    st.integers(min_value=0, max_value=255).filter(lambda o: o != 127),
    _octet,
    _octet,
    _octet,
).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}")

# mgmt_ip where last octet < 255 so +1 doesn't overflow to 256
# (the function does str(int(parts[-1]) + 1), so 255 → "256" which is technically
# returned but is a valid string result per the implementation)
mgmt_ip_strategy = st.tuples(
    _octet, _octet, _octet, _octet
).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}")

# Non-empty list of IPs (for HA lists)
ip_list = st.lists(ipv4_address, min_size=1, max_size=5)

# Empty list
empty_list = st.just([])


# --- Property 1: Standalone IP Resolution Fallback Chain ---


@given(
    mysql_ip=ipv4_address,
    db_host=non_localhost_ip,
    mgmt_ip=mgmt_ip_strategy,
    ha_mode=st.just(False),
)
@settings(max_examples=25)
def test_property1_mysql_ip_takes_priority(mysql_ip, db_host, mgmt_ip, ha_mode):
    """
    **Validates: Requirements 2.1, 2.2**

    For any standalone config where mysql_ip is present, resolve_mysql_ip
    SHALL return mysql_ip regardless of other fields.
    """
    config = {
        "ha_mode": ha_mode,
        "mysql_ip": mysql_ip,
        "db_host": db_host,
        "mgmt_ip": mgmt_ip,
    }
    result = resolve_mysql_ip(config)
    assert result == mysql_ip


@given(
    db_host=non_localhost_ip,
    mgmt_ip=mgmt_ip_strategy,
)
@settings(max_examples=25)
def test_property1_db_host_fallback_when_no_mysql_ip(db_host, mgmt_ip):
    """
    **Validates: Requirements 2.1, 2.3**

    For any standalone config where mysql_ip is absent and db_host is a valid
    non-localhost IP, resolve_mysql_ip SHALL return db_host.
    """
    config = {
        "db_host": db_host,
        "mgmt_ip": mgmt_ip,
    }
    result = resolve_mysql_ip(config)
    assert result == db_host


@given(mgmt_ip=mgmt_ip_strategy)
@settings(max_examples=25)
def test_property1_mgmt_ip_last_octet_plus_one_fallback(mgmt_ip):
    """
    **Validates: Requirements 2.1, 2.4**

    For any standalone config where both mysql_ip and a valid db_host are absent,
    resolve_mysql_ip SHALL return mgmt_ip with last octet incremented by one.
    """
    config = {"mgmt_ip": mgmt_ip}
    result = resolve_mysql_ip(config)

    parts = mgmt_ip.split(".")
    expected_parts = parts[:-1] + [str(int(parts[-1]) + 1)]
    expected = ".".join(expected_parts)
    assert result == expected


@given(mgmt_ip=mgmt_ip_strategy)
@settings(max_examples=25)
def test_property1_localhost_db_host_skipped(mgmt_ip):
    """
    **Validates: Requirements 2.1, 2.3, 2.4**

    For any standalone config where db_host is localhost or 127.0.0.1,
    it SHALL be skipped and the function falls through to mgmt_ip + 1.
    """
    for localhost_val in ["localhost", "127.0.0.1"]:
        config = {"db_host": localhost_val, "mgmt_ip": mgmt_ip}
        result = resolve_mysql_ip(config)

        parts = mgmt_ip.split(".")
        expected_parts = parts[:-1] + [str(int(parts[-1]) + 1)]
        expected = ".".join(expected_parts)
        assert result == expected


@given(
    mysql_ip=st.one_of(st.none(), st.just("")),
    db_host=st.one_of(st.none(), st.just(""), st.just("localhost"), st.just("127.0.0.1")),
    mgmt_ip=mgmt_ip_strategy,
    extra_keys=st.fixed_dictionaries({}, optional={
        "ha_mode": st.just(False),
        "db_mode": st.text(min_size=0, max_size=10),
    }),
)
@settings(max_examples=25)
def test_property1_full_fallback_chain(mysql_ip, db_host, mgmt_ip, extra_keys):
    """
    **Validates: Requirements 2.1, 2.2, 2.3, 2.4**

    For any standalone config, the fallback chain is:
    mysql_ip (if truthy) → db_host (if valid non-localhost) → mgmt_ip + 1.
    """
    config = {"mgmt_ip": mgmt_ip}
    config.update(extra_keys)

    if mysql_ip:
        config["mysql_ip"] = mysql_ip
    if db_host:
        config["db_host"] = db_host

    result = resolve_mysql_ip(config)

    # Determine expected result by following the fallback chain
    if mysql_ip:
        expected = mysql_ip
    elif db_host and db_host not in ("localhost", "127.0.0.1"):
        expected = db_host
    else:
        parts = mgmt_ip.split(".")
        expected_parts = parts[:-1] + [str(int(parts[-1]) + 1)]
        expected = ".".join(expected_parts)

    assert result == expected


# --- Property 2: HA Mode IP Resolution ---


@given(ha_mysql_ips=ip_list)
@settings(max_examples=25)
def test_property2_ha_mysql_ips_takes_priority(ha_mysql_ips):
    """
    **Validates: Requirements 2.5**

    For any HA config with a non-empty ha_mysql_ips list, resolve_mysql_ip
    SHALL return the first entry from ha_mysql_ips.
    """
    config = {
        "ha_mode": True,
        "ha_mysql_ips": ha_mysql_ips,
        "ha_storage_ips": ["10.99.99.99"],  # should be ignored
    }
    result = resolve_mysql_ip(config)
    assert result == ha_mysql_ips[0]


@given(ha_storage_ips=ip_list)
@settings(max_examples=25)
def test_property2_ha_storage_ips_fallback(ha_storage_ips):
    """
    **Validates: Requirements 2.5**

    For any HA config where ha_mysql_ips is absent/empty but ha_storage_ips
    is non-empty, resolve_mysql_ip SHALL return the first ha_storage_ips entry.
    """
    # Test with ha_mysql_ips absent
    config_absent = {
        "ha_mode": True,
        "ha_storage_ips": ha_storage_ips,
    }
    assert resolve_mysql_ip(config_absent) == ha_storage_ips[0]

    # Test with ha_mysql_ips empty
    config_empty = {
        "ha_mode": True,
        "ha_mysql_ips": [],
        "ha_storage_ips": ha_storage_ips,
    }
    assert resolve_mysql_ip(config_empty) == ha_storage_ips[0]


@given(
    ha_mysql_ips=st.one_of(st.none(), empty_list),
    ha_storage_ips=st.one_of(st.none(), empty_list),
)
@settings(max_examples=25)
def test_property2_ha_default_fallback(ha_mysql_ips, ha_storage_ips):
    """
    **Validates: Requirements 2.5**

    For any HA config where both ha_mysql_ips and ha_storage_ips are
    absent or empty, resolve_mysql_ip SHALL return '192.168.1.11'.
    """
    config = {"ha_mode": True}
    if ha_mysql_ips is not None:
        config["ha_mysql_ips"] = ha_mysql_ips
    if ha_storage_ips is not None:
        config["ha_storage_ips"] = ha_storage_ips

    result = resolve_mysql_ip(config)
    assert result == "192.168.1.11"


@given(
    ha_mysql_ips=st.one_of(st.none(), empty_list, ip_list),
    ha_storage_ips=st.one_of(st.none(), empty_list, ip_list),
)
@settings(max_examples=25)
def test_property2_full_ha_fallback_chain(ha_mysql_ips, ha_storage_ips):
    """
    **Validates: Requirements 2.5**

    For any HA config, the resolution follows: first ha_mysql_ips entry
    → first ha_storage_ips entry → default '192.168.1.11'.
    """
    config = {"ha_mode": True}
    if ha_mysql_ips is not None:
        config["ha_mysql_ips"] = ha_mysql_ips
    if ha_storage_ips is not None:
        config["ha_storage_ips"] = ha_storage_ips

    result = resolve_mysql_ip(config)

    # Determine expected by following the HA fallback chain
    if ha_mysql_ips:
        expected = ha_mysql_ips[0]
    elif ha_storage_ips:
        expected = ha_storage_ips[0]
    else:
        expected = "192.168.1.11"

    assert result == expected
