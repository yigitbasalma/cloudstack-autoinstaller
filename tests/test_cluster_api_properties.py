# Feature: hypervisor-node-onboarding, Property 1: API response contains all topology fields from config
"""
Property-based test: For any valid config dict with create-mode fields,
the topology response contains all 13 required Cluster_Topology fields
and each field's value matches the corresponding value derived from the config.

Validates: Requirements 1.2, 1.3
"""

from unittest.mock import patch

from hypothesis import given, settings
from hypothesis import strategies as st

import sys
import os

# Add vcontroller to path so we can import the module under test
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))

from src.cluster_api import ClusterAPI
import src.cluster_api as _cluster_api_module

REQUIRED_TOPOLOGY_FIELDS = [
    "version",
    "cluster_name",
    "domain",
    "storage_separate",
    "mgmt_bond",
    "storage_bond",
    "bond_mode",
    "mgmt_bridge_name",
    "storage_bridge_name",
    "mgmt_bond_name",
    "storage_bond_name",
    "storage_backend",
    "ceph_public_network",
    "ha_mode",
    "mgmt_ip",
    "primary_dns",
    "secondary_dns",
    "nfs_server_ip",
    "nfs_primary_path",
    "nfs_secondary_path",
    "nfs_system_reserved_path",
    "public_separate",
    "guest_separate",
    "public_bond",
    "guest_bond",
]


def extract_topology(config: dict) -> dict:
    """Reference extraction logic matching _build_topology_response."""
    response = {
        "version": 1,
        "cluster_name": config.get("cluster_name", ""),
        "domain": config.get("domain", "cloud.local"),
        "storage_separate": config.get("storage_separate", False),
        "mgmt_bond": config.get("mgmt_bond", False),
        "storage_bond": config.get("storage_bond", False),
        "bond_mode": config.get("bond_mode", ""),
        "mgmt_bridge_name": config.get("mgmt_bridge_name", "mgmtbr0"),
        "storage_bridge_name": config.get("storage_bridge_name", "storagebr0"),
        "mgmt_bond_name": config.get("mgmt_bond_name", "bond-mgmt"),
        "storage_bond_name": config.get("storage_bond_name", "bond-storage"),
        "storage_backend": config.get("storage_backend", ""),
        "ceph_public_network": config.get("ceph_public_network", ""),
        "ha_mode": bool(config.get("ha_mode", False)),
        "primary_dns": config.get("primary_dns", ""),
        "secondary_dns": config.get("secondary_dns", ""),
        "nfs_server_ip": config.get("nfs_server_ip", ""),
        "nfs_primary_path": config.get("nfs_primary_path", "/export/primary"),
        "nfs_secondary_path": config.get("nfs_secondary_path", "/export/secondary"),
        "nfs_system_reserved_path": config.get("nfs_system_reserved_path", "/export/system_reserved"),
        "public_separate": config.get("public_separate", False),
        "guest_separate": config.get("guest_separate", False),
        "public_bond": config.get("public_bond", False),
        "guest_bond": config.get("guest_bond", False),
    }

    if config.get("ha_mode"):
        response["ha_vip"] = config.get("ha_vip", "")
        response["ha_mgmt_ips"] = config.get("ha_mgmt_ips", [])
    else:
        response["mgmt_ip"] = config.get("mgmt_ip", "")

    return response


# --- Hypothesis strategies ---

# Generate valid IPv4 with CIDR (e.g. "10.0.1.5/24")
ipv4_address = st.tuples(
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}")

cidr_prefix = st.integers(min_value=0, max_value=32)

ip_with_cidr = st.tuples(ipv4_address, cidr_prefix).map(lambda t: f"{t[0]}/{t[1]}")

# Safe text that avoids problematic characters for config values
safe_text = st.text(
    alphabet=st.characters(whitelist_categories=("L", "N", "P"), max_codepoint=127),
    min_size=0,
    max_size=50,
)

# Optional bridge/bond name overrides
optional_bridge_name = st.one_of(st.none(), safe_text)

# Full valid config dict strategy
valid_config = st.fixed_dictionaries(
    {
        "mode": st.just("create"),
        "cluster_name": safe_text,
        "storage_separate": st.booleans(),
        "mgmt_bond": st.booleans(),
        "storage_bond": st.booleans(),
        "bond_mode": safe_text,
        "storage_backend": safe_text,
        "ceph_public_network": safe_text,
        "host_ip": ip_with_cidr,
        "mgmt_ip": ipv4_address,
        "primary_dns": safe_text,
        "secondary_dns": safe_text,
    },
    optional={
        "mgmt_bridge_name": safe_text,
        "storage_bridge_name": safe_text,
        "mgmt_bond_name": safe_text,
        "storage_bond_name": safe_text,
        "nfs_server_ip": safe_text,
        "nfs_primary_path": safe_text,
        "nfs_secondary_path": safe_text,
        "nfs_system_reserved_path": safe_text,
    },
)


# --- Property tests ---


@given(config=valid_config)
@settings(max_examples=25)
def test_property1_extract_topology_contains_all_fields_and_values_match(config):
    """
    **Validates: Requirements 1.2, 1.3**

    For any valid config dict, the extracted topology response contains
    all 13 required Cluster_Topology fields and values match the source config.
    """
    topology = extract_topology(config)

    # All required fields must be present (for non-HA config, mgmt_ip is included)
    for field in REQUIRED_TOPOLOGY_FIELDS:
        assert field in topology, f"Missing required field: {field}"

    assert len(topology) == 25

    # Values must match the source config
    assert topology["version"] == 1
    assert topology["cluster_name"] == config.get("cluster_name", "")
    assert topology["storage_separate"] == config.get("storage_separate", False)
    assert topology["mgmt_bond"] == config.get("mgmt_bond", False)
    assert topology["storage_bond"] == config.get("storage_bond", False)
    assert topology["bond_mode"] == config.get("bond_mode", "")
    assert topology["mgmt_bridge_name"] == config.get("mgmt_bridge_name", "mgmtbr0")
    assert topology["storage_bridge_name"] == config.get("storage_bridge_name", "storagebr0")
    assert topology["mgmt_bond_name"] == config.get("mgmt_bond_name", "bond-mgmt")
    assert topology["storage_bond_name"] == config.get("storage_bond_name", "bond-storage")
    assert topology["storage_backend"] == config.get("storage_backend", "")
    assert topology["ceph_public_network"] == config.get("ceph_public_network", "")

    # mgmt_ip should match the config's mgmt_ip for non-HA mode
    assert topology["mgmt_ip"] == config.get("mgmt_ip", "")


@given(config=valid_config)
@settings(max_examples=25)
def test_property1_build_topology_via_mock_matches_extraction(config):
    """
    **Validates: Requirements 1.2, 1.3**

    For any valid config dict, calling _build_topology_response (with load_config
    mocked to return the config) produces the same result as the reference
    extraction logic.
    """
    api = ClusterAPI.__new__(ClusterAPI)

    with patch.object(_cluster_api_module, "load_config", return_value=config):
        actual = api._build_topology_response()

    expected = extract_topology(config)

    # All required fields must be present (for non-HA config)
    for field in REQUIRED_TOPOLOGY_FIELDS:
        assert field in actual, f"Missing required field: {field}"

    # Actual response must match reference extraction exactly
    assert actual == expected
