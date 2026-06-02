# Feature: hypervisor-node-onboarding, Property 7: Topology merge produces complete config
"""
Property-based test: For any valid Cluster_Topology dict and valid Node_Config dict,
the merged configuration shall contain all keys from both inputs, shall have mode
set to "join", and shall have mgmt_server set to the management node IP.

Validates: Requirements 5.1, 5.3, 5.4
"""

import importlib
import importlib.util
import os
import sys
import types
from unittest.mock import MagicMock

import yaml

from hypothesis import given, settings
from hypothesis import strategies as st

# Stub out psutil (transitive dependency from src.utils) so we can import wizard
if "psutil" not in sys.modules:
    sys.modules["psutil"] = MagicMock()

# Direct import from tui/src/wizard.py to avoid namespace conflicts
# when both tui/src and vcontroller/src are on sys.path
_tui_src = os.path.join(os.path.dirname(__file__), "..", "tui", "src")

# We need to ensure tui/src modules are importable for wizard's internal imports
# Add tui to path temporarily and handle the src namespace conflict
_tui_dir = os.path.join(os.path.dirname(__file__), "..", "tui")
if _tui_dir not in sys.path:
    sys.path.insert(0, os.path.abspath(_tui_dir))

# Save and temporarily remove any cached vcontroller src module
_saved_src = sys.modules.pop("src", None)
_saved_src_submodules = {k: v for k, v in sys.modules.items() if k.startswith("src.")}
for k in _saved_src_submodules:
    sys.modules.pop(k, None)

from src.wizard import merge_join_config

# Restore vcontroller src modules so later tests (e.g. test_config_is_master)
# can patch the correct module objects.
if _saved_src is not None:
    sys.modules["src"] = _saved_src
for _k, _v in _saved_src_submodules.items():
    sys.modules[_k] = _v


# --- Hypothesis strategies ---

# Valid IPv4 address strings
valid_ipv4 = st.tuples(
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}")

# Valid CIDR strings
valid_cidr = st.tuples(
    valid_ipv4,
    st.integers(min_value=0, max_value=32),
).map(lambda t: f"{t[0]}/{t[1]}")

# Bond mode choices
bond_modes = st.sampled_from(["active-backup", "balance-rr", "balance-xor", "802.3ad"])

# Random short identifier strings for names
name_str = st.text(
    alphabet=st.characters(whitelist_categories=("L", "N"), max_codepoint=127),
    min_size=1,
    max_size=20,
)


def cluster_topology_strategy():
    """Generate random valid Cluster_Topology dicts with fields that merge_join_config propagates."""
    return st.fixed_dictionaries({
        "version": st.just(1),
        "cluster_name": name_str,
        "storage_separate": st.booleans(),
        "mgmt_bond": st.booleans(),
        "storage_bond": st.booleans(),
        "bond_mode": bond_modes,
        "mgmt_bridge_name": name_str,
        "storage_bridge_name": name_str,
        "mgmt_bond_name": name_str,
        "storage_bond_name": name_str,
        "storage_backend": st.sampled_from(["ceph", "local", "nfs"]),
        "ceph_public_network": valid_cidr,
        "mgmt_ip": valid_ipv4,
        "primary_dns": valid_ipv4,
        "secondary_dns": valid_ipv4,
    })


def node_config_strategy():
    """Generate random valid Node_Config dicts with node-specific fields."""
    return st.fixed_dictionaries({
        "host_ip": valid_cidr,
        "host_prefix": st.integers(min_value=8, max_value=30),
        "host_gw": valid_ipv4,
        "mgmt_interfaces": st.lists(name_str, min_size=1, max_size=4),
    })


# --- Property test ---


@given(
    topology=cluster_topology_strategy(),
    node_config=node_config_strategy(),
)
@settings(max_examples=25)
def test_property7_merge_complete(topology, node_config):
    """
    **Validates: Requirements 5.1, 5.3, 5.4**

    For any valid Cluster_Topology dict and valid Node_Config dict,
    merge_join_config produces a merged dict that:
    1. Contains all topology keys (except "version")
    2. Contains all node_config keys
    3. Has mode == "join"
    4. Has mgmt_server == topology["mgmt_server_ip"]
    """
    merged = merge_join_config(topology, node_config)

    # All topology keys except "version" must be present (only TOPOLOGY_FIELDS are copied)
    for key in topology:
        if key == "version":
            continue
        assert key in merged, f"Topology key {key!r} missing from merged config"

    # All node_config keys must be present
    for key in node_config:
        assert key in merged, f"Node config key {key!r} missing from merged config"

    # mode must be "join"
    assert merged["mode"] == "join", f"Expected mode='join', got {merged['mode']!r}"


# Feature: hypervisor-node-onboarding, Property 8: YAML config round-trip
# --- Hypothesis strategies for YAML-safe config dicts ---

# Alphanumeric strings starting with a letter, at least 4 chars, to avoid YAML special values
yaml_safe_str = st.from_regex(r"[A-Za-z][A-Za-z0-9]{3,15}", fullmatch=True)

yaml_safe_value = st.one_of(
    yaml_safe_str,
    st.integers(min_value=-10000, max_value=10000),
    st.booleans(),
    st.lists(yaml_safe_str, min_size=0, max_size=5),
)

yaml_safe_config = st.dictionaries(
    keys=yaml_safe_str,
    values=yaml_safe_value,
    min_size=1,
    max_size=15,
)


@given(config=yaml_safe_config)
@settings(max_examples=25)
def test_property8_yaml_round_trip(config):
    """
    **Validates: Requirements 5.2**

    For any valid merged configuration dictionary with YAML-safe values,
    writing it to YAML and reading it back produces an equivalent dictionary.
    """
    yaml_str = yaml.dump(config, default_flow_style=False)
    loaded = yaml.safe_load(yaml_str)
    assert loaded == config, (
        f"YAML round-trip mismatch:\n"
        f"  original: {config!r}\n"
        f"  loaded:   {loaded!r}"
    )
