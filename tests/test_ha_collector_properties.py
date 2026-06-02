# Feature: tui-enable-ha, Properties 1, 2, 3, 5, 6
"""
Property-based tests for HA collector merge and visibility logic.

Tests the should_show_enable_ha, merge_ha_config functions and
HA config structure/pre-fill correctness.
"""

import os
import sys
from unittest.mock import MagicMock

import yaml
from hypothesis import given, settings, assume
from hypothesis import strategies as st

# Stub psutil before any tui imports
if "psutil" not in sys.modules:
    sys.modules["psutil"] = MagicMock()

_tui_dir = os.path.join(os.path.dirname(__file__), "..", "tui")
_tui_abs = os.path.abspath(_tui_dir)

# Clear any cached src modules so we get the tui versions
for k in list(sys.modules.keys()):
    if k.startswith("src.") or k == "src":
        sys.modules.pop(k, None)
# Ensure tui/ is at the front of sys.path
if _tui_abs in sys.path:
    sys.path.remove(_tui_abs)
sys.path.insert(0, _tui_abs)

from src.ha_collector import should_show_enable_ha, merge_ha_config


# ---------------------------------------------------------------------------
# Hypothesis strategies
# ---------------------------------------------------------------------------

# Valid IPv4 address strings
valid_ipv4 = st.tuples(
    st.integers(min_value=1, max_value=254),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=1, max_value=254),
).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}")

# Short safe strings for config keys/values (avoid YAML special values)
safe_str = st.from_regex(r"[a-z][a-z0-9_]{2,12}", fullmatch=True)

# Mode values — mix of the valid 'active' and other values
mode_values = st.one_of(
    st.just("active"),
    st.just("join"),
    st.just("upgrade"),
    safe_str,
    st.none(),
)

# ha_mode values — mix of truthy and falsy
ha_mode_values = st.one_of(
    st.just(True),
    st.just(False),
    st.just(None),
)


def config_for_visibility():
    """Generate config dicts with varying mode, ha_mode, and is_master for visibility testing."""
    return st.fixed_dictionaries({
        "mode": mode_values,
        "ha_mode": ha_mode_values,
        "is_master": st.one_of(st.just(True), st.just(False), st.just(None)),
    })



def standalone_config_strategy():
    """Generate a representative standalone config dict with random values."""
    return st.fixed_dictionaries({
        "mode": st.just("create"),
        "cluster_name": safe_str,
        "ha_mode": st.just(False),
        "host_ip": valid_ipv4,
        "mgmt_ip": valid_ipv4,
        "db_host": valid_ipv4,
        "mysql_ip": valid_ipv4,
        "storage_separate": st.booleans(),
        "storage_backend": st.sampled_from(["ceph", "local", "nfs"]),
        "ceph_public_network": st.just("10.0.0.0/24"),
        "db_mode": st.sampled_from(["auto", "manual"]),
        "mgmt_bond": st.booleans(),
        "bond_mode": st.sampled_from(["active-backup", "balance-rr"]),
    })


def ha_input_strategy(with_storage):
    """Generate a valid HA config dict as returned by collect_ha_config."""
    base = st.fixed_dictionaries({
        "ha_mgmt_ips": st.lists(valid_ipv4, min_size=3, max_size=3),
        "ha_mysql_ips": st.lists(valid_ipv4, min_size=3, max_size=3),
        "ha_haproxy_ips": st.lists(valid_ipv4, min_size=2, max_size=2),
        "ha_vip": valid_ipv4,
    })
    if with_storage:
        return st.fixed_dictionaries({
            "ha_mgmt_ips": st.lists(valid_ipv4, min_size=3, max_size=3),
            "ha_mysql_ips": st.lists(valid_ipv4, min_size=3, max_size=3),
            "ha_haproxy_ips": st.lists(valid_ipv4, min_size=2, max_size=2),
            "ha_vip": valid_ipv4,
            "ha_storage_ips": st.lists(valid_ipv4, min_size=3, max_size=3),
        })
    return base


# ---------------------------------------------------------------------------
# Property 1: Menu visibility condition
# Feature: tui-enable-ha, Property 1: Menu visibility condition
# ---------------------------------------------------------------------------


@given(config=config_for_visibility())
@settings(max_examples=100)
def test_property1_menu_visibility(config):
    """
    **Validates: Requirements 1.1, 1.2**

    For any configuration dict with arbitrary mode and ha_mode values,
    should_show_enable_ha returns True iff mode == 'create' and ha_mode
    is falsy (False, None, or absent).
    """
    result = should_show_enable_ha(config)
    expected = config.get("mode") == "active" and not config.get("ha_mode") and config.get("is_master")
    assert result == expected, (
        f"should_show_enable_ha({config!r}) = {result}, expected {expected}"
    )


# ---------------------------------------------------------------------------
# Property 2: Merge correctness — all HA fields set and existing keys preserved
# Feature: tui-enable-ha, Property 2: Merge correctness
# ---------------------------------------------------------------------------


@given(
    existing=standalone_config_strategy(),
    data=st.data(),
)
@settings(max_examples=100)
def test_property2_merge_correctness(existing, data):
    """
    **Validates: Requirements 4.2, 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.7**

    For any valid existing standalone config and any valid HA input,
    merge_ha_config produces a result where:
    - ha_mode is True
    - ha_mgmt_ips equals the input list (length 3)
    - ha_mysql_ips equals the input list (length 3)
    - ha_haproxy_ips equals the input list (length 2)
    - ha_vip equals the input VIP string
    - ha_storage_ips present iff storage_separate is True
    - All pre-existing non-HA keys are present with unchanged values
    """
    storage_sep = existing["storage_separate"]
    ha_input = data.draw(ha_input_strategy(with_storage=storage_sep))

    merged = merge_ha_config(existing, ha_input)

    # ha_mode must be True
    assert merged["ha_mode"] is True

    # HA IP lists must match input exactly
    assert merged["ha_mgmt_ips"] == ha_input["ha_mgmt_ips"]
    assert len(merged["ha_mgmt_ips"]) == 3

    assert merged["ha_mysql_ips"] == ha_input["ha_mysql_ips"]
    assert len(merged["ha_mysql_ips"]) == 3

    assert merged["ha_haproxy_ips"] == ha_input["ha_haproxy_ips"]
    assert len(merged["ha_haproxy_ips"]) == 2

    assert merged["ha_vip"] == ha_input["ha_vip"]
    assert isinstance(merged["ha_vip"], str)

    # Conditional storage IPs
    if storage_sep:
        assert merged["ha_storage_ips"] == ha_input["ha_storage_ips"]
        assert len(merged["ha_storage_ips"]) == 3
    else:
        assert "ha_storage_ips" not in merged

    # All pre-existing keys preserved (values may differ for ha_mode, db_host)
    ha_updated_keys = {"ha_mode", "db_host"}
    for key in existing:
        assert key in merged, f"existing key '{key}' missing from merged config"
        if key not in ha_updated_keys:
            assert merged[key] == existing[key], (
                f"existing key '{key}' changed: {existing[key]!r} -> {merged[key]!r}"
            )

    # Inputs must not be mutated
    assert existing.get("ha_mode") is False  # original unchanged



# ---------------------------------------------------------------------------
# Property 3: Config YAML round-trip
# Feature: tui-enable-ha, Property 3: Config YAML round-trip
# ---------------------------------------------------------------------------


def merged_config_strategy():
    """Generate a merged HA config dict suitable for YAML round-trip testing."""
    return st.fixed_dictionaries({
        "mode": st.just("create"),
        "cluster_name": safe_str,
        "ha_mode": st.just(True),
        "host_ip": valid_ipv4,
        "mgmt_ip": valid_ipv4,
        "db_host": valid_ipv4,
        "mysql_ip": valid_ipv4,
        "storage_separate": st.booleans(),
        "storage_backend": st.sampled_from(["ceph", "local", "nfs"]),
        "db_mode": st.sampled_from(["auto", "manual"]),
        "ha_mgmt_ips": st.lists(valid_ipv4, min_size=3, max_size=3),
        "ha_mysql_ips": st.lists(valid_ipv4, min_size=3, max_size=3),
        "ha_haproxy_ips": st.lists(valid_ipv4, min_size=2, max_size=2),
        "ha_vip": valid_ipv4,
    })


@given(config=merged_config_strategy())
@settings(max_examples=100)
def test_property3_yaml_round_trip(config):
    """
    **Validates: Requirements 4.3**

    For any valid merged HA configuration dict, serializing to YAML
    and deserializing back produces an equivalent dict.
    """
    yaml_str = yaml.dump(config, default_flow_style=False)
    loaded = yaml.safe_load(yaml_str)
    assert loaded == config, (
        f"YAML round-trip mismatch:\n"
        f"  original: {config!r}\n"
        f"  loaded:   {loaded!r}"
    )


# ---------------------------------------------------------------------------
# Property 5: HA config structure — correct list sizes and conditional storage
# Feature: tui-enable-ha, Property 5: HA config structure
# ---------------------------------------------------------------------------


@given(
    existing=standalone_config_strategy(),
    data=st.data(),
)
@settings(max_examples=100)
def test_property5_ha_config_structure(existing, data):
    """
    **Validates: Requirements 2.1, 2.3, 2.4, 2.5, 2.7, 2.8**

    For any valid HA config produced via merge_ha_config:
    - ha_mgmt_ips has exactly 3 elements
    - ha_mysql_ips has exactly 3 elements
    - ha_haproxy_ips has exactly 2 elements
    - ha_vip is a non-empty string
    - If storage_separate is True, ha_storage_ips has exactly 3 elements
    - If storage_separate is False, ha_storage_ips is absent
    """
    storage_sep = existing["storage_separate"]
    ha_input = data.draw(ha_input_strategy(with_storage=storage_sep))

    merged = merge_ha_config(existing, ha_input)

    assert len(merged["ha_mgmt_ips"]) == 3
    assert len(merged["ha_mysql_ips"]) == 3
    assert len(merged["ha_haproxy_ips"]) == 2
    assert isinstance(merged["ha_vip"], str) and len(merged["ha_vip"]) > 0

    if storage_sep:
        assert "ha_storage_ips" in merged
        assert len(merged["ha_storage_ips"]) == 3
    else:
        assert "ha_storage_ips" not in merged


# ---------------------------------------------------------------------------
# Property 6: Pre-fill from existing config
# Feature: tui-enable-ha, Property 6: Pre-fill from existing config
# ---------------------------------------------------------------------------


@given(
    existing=standalone_config_strategy(),
)
@settings(max_examples=100)
def test_property6_prefill_from_existing(existing):
    """
    **Validates: Requirements 2.2, 2.6**

    For any existing standalone config containing mgmt_ip and mysql_ip/db_host,
    when the HA input's first management IP equals mgmt_ip and first MySQL IP
    equals mysql_ip (or db_host), the merged config preserves this pre-fill
    relationship.
    """
    mgmt_ip = existing["mgmt_ip"]
    mysql_ip = existing.get("mysql_ip") or existing.get("db_host", "")

    storage_sep = existing["storage_separate"]

    # Build HA input that simulates pre-fill: first IPs match existing config
    ha_input = {
        "ha_mgmt_ips": [mgmt_ip, "10.1.1.2", "10.1.1.3"],
        "ha_mysql_ips": [mysql_ip, "10.2.1.2", "10.2.1.3"],
        "ha_haproxy_ips": ["10.3.1.1", "10.3.1.2"],
        "ha_vip": "10.4.1.1",
    }
    if storage_sep:
        ha_input["ha_storage_ips"] = ["10.5.1.1", "10.5.1.2", "10.5.1.3"]

    merged = merge_ha_config(existing, ha_input)

    # First management IP must equal existing mgmt_ip
    assert merged["ha_mgmt_ips"][0] == existing["mgmt_ip"], (
        f"First mgmt IP {merged['ha_mgmt_ips'][0]!r} != "
        f"existing mgmt_ip {existing['mgmt_ip']!r}"
    )

    # First MySQL IP must equal existing mysql_ip or db_host
    expected_mysql = existing.get("mysql_ip") or existing.get("db_host", "")
    assert merged["ha_mysql_ips"][0] == expected_mysql, (
        f"First MySQL IP {merged['ha_mysql_ips'][0]!r} != "
        f"expected {expected_mysql!r}"
    )
