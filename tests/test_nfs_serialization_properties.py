# Feature: nfs-storage-backend, Property 7: YAML config round-trip preserves NFS configuration
# Feature: nfs-storage-backend, Property 8: JSON topology round-trip preserves NFS configuration
"""
Property-based tests for NFS configuration serialization round-trips.

Property 7: For any valid config dict with storage_backend == "nfs" and a valid
nfs_server_ip, serializing to YAML via yaml.dump and deserializing via
yaml.safe_load produces an equivalent dictionary.

Property 8: For any valid Cluster API topology response dict with
storage_backend == "nfs" and a valid nfs_server_ip, serializing to JSON via
json.dumps and deserializing via json.loads produces an equivalent dictionary.
"""

import json

import yaml
from hypothesis import given, settings
from hypothesis import strategies as st


# ---------------------------------------------------------------------------
# Hypothesis strategies
# ---------------------------------------------------------------------------

# Valid IPv4 address strings
ipv4_strategy = st.tuples(
    st.integers(min_value=1, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=1, max_value=254),
).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}")

# YAML-safe strings: alphanumeric starting with a letter, at least 4 chars.
# This avoids YAML special values like "yes", "no", "true", "null" being
# parsed as booleans/None.
yaml_safe_str = st.from_regex(r"[a-zA-Z][a-zA-Z0-9]{3,15}", fullmatch=True)

# Valid CIDR strings
valid_cidr = st.tuples(
    ipv4_strategy,
    st.integers(min_value=0, max_value=32),
).map(lambda t: f"{t[0]}/{t[1]}")


# ---------------------------------------------------------------------------
# Strategy: NFS config dict (for YAML round-trip — Property 7)
# ---------------------------------------------------------------------------

def nfs_config_strategy():
    """Generate random valid NFS config dicts resembling /etc/cloudstack/config.yaml."""
    return st.fixed_dictionaries({
        "storage_backend": st.just("nfs"),
        "nfs_server_ip": ipv4_strategy,
        "host_ip": ipv4_strategy,
        "cluster_name": yaml_safe_str,
        "mode": st.sampled_from(["create", "join"]),
        "db_mode": st.sampled_from(["auto", "manual"]),
        "mgmt_bond": st.booleans(),
        "storage_separate": st.booleans(),
    })


# ---------------------------------------------------------------------------
# Strategy: NFS topology response dict (for JSON round-trip — Property 8)
# ---------------------------------------------------------------------------

def nfs_topology_strategy():
    """Generate random valid NFS topology response dicts resembling Cluster API output."""
    return st.fixed_dictionaries({
        "version": st.just(1),
        "cluster_name": yaml_safe_str,
        "storage_backend": st.just("nfs"),
        "nfs_server_ip": ipv4_strategy,
        "storage_separate": st.booleans(),
        "mgmt_bond": st.booleans(),
        "storage_bond": st.booleans(),
        "bond_mode": st.sampled_from(["active-backup", "balance-rr", "balance-xor", "802.3ad"]),
        "mgmt_bridge_name": yaml_safe_str,
        "storage_bridge_name": yaml_safe_str,
        "mgmt_bond_name": yaml_safe_str,
        "storage_bond_name": yaml_safe_str,
        "ceph_public_network": valid_cidr,
        "mgmt_server_ip": ipv4_strategy,
        "primary_dns": ipv4_strategy,
        "secondary_dns": ipv4_strategy,
    })


# ---------------------------------------------------------------------------
# Property 7 — YAML config round-trip preserves NFS configuration
# ---------------------------------------------------------------------------

@given(config=nfs_config_strategy())
@settings(max_examples=100)
def test_property7_yaml_config_round_trip(config):
    """
    **Validates: Requirements 8.1**

    For any valid config dict with storage_backend == "nfs" and a valid
    nfs_server_ip, serializing to YAML via yaml.dump and deserializing via
    yaml.safe_load produces an equivalent dictionary.
    """
    yaml_str = yaml.dump(config)
    restored = yaml.safe_load(yaml_str)
    assert restored == config, (
        f"YAML round-trip mismatch:\n"
        f"  original: {config!r}\n"
        f"  restored: {restored!r}"
    )


# ---------------------------------------------------------------------------
# Property 8 — JSON topology round-trip preserves NFS configuration
# ---------------------------------------------------------------------------

@given(topology=nfs_topology_strategy())
@settings(max_examples=100)
def test_property8_json_topology_round_trip(topology):
    """
    **Validates: Requirements 8.2**

    For any valid Cluster API topology response dict with storage_backend == "nfs"
    and a valid nfs_server_ip, serializing to JSON via json.dumps and deserializing
    via json.loads produces an equivalent dictionary.
    """
    json_str = json.dumps(topology)
    restored = json.loads(json_str)
    assert restored == topology, (
        f"JSON round-trip mismatch:\n"
        f"  original: {topology!r}\n"
        f"  restored: {restored!r}"
    )
