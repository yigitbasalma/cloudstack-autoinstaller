# Feature: hypervisor-node-onboarding, Property 9: JSON topology serialization round-trip
"""
Property-based test: For any valid Cluster_Topology dictionary, serializing to JSON
and then deserializing shall produce an equivalent dictionary.

Validates: Requirements 6.1, 6.2, 6.3
"""

import importlib
import importlib.util
import os
import sys

from hypothesis import given, settings
from hypothesis import strategies as st

# Direct import from tui/src/cluster_config.py to avoid namespace conflicts
# when both tui/src and vcontroller/src are on sys.path
_cluster_config_path = os.path.join(os.path.dirname(__file__), "..", "tui", "src", "cluster_config.py")
_spec = importlib.util.spec_from_file_location("tui_cluster_config", _cluster_config_path)
_cluster_config_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_cluster_config_mod)

serialize_topology = _cluster_config_mod.serialize_topology
deserialize_topology = _cluster_config_mod.deserialize_topology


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
    """Generate random valid Cluster_Topology dicts with all 13 required fields."""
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
        "mgmt_server_ip": valid_ipv4,
        "primary_dns": valid_ipv4,
        "secondary_dns": valid_ipv4,
    })


# --- Property test ---


@given(topology=cluster_topology_strategy())
@settings(max_examples=25)
def test_property9_json_serialization_round_trip(topology):
    """
    **Validates: Requirements 6.1, 6.2, 6.3**

    For any valid Cluster_Topology dictionary, serializing to JSON via
    serialize_topology and then deserializing via deserialize_topology
    shall produce an equivalent dictionary.
    """
    json_str = serialize_topology(topology)
    restored = deserialize_topology(json_str)
    assert restored == topology, (
        f"JSON round-trip mismatch:\n"
        f"  original: {topology!r}\n"
        f"  restored: {restored!r}"
    )
