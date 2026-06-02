# Feature: nfs-storage-backend, Property 5: Cluster API topology response includes NFS fields
"""
Property-based test: For any config with storage_backend="nfs" and a valid
nfs_server_ip (IPv4), the topology response from _build_topology_response()
contains storage_backend="nfs" and nfs_server_ip equal to the configured value.

Validates: Requirements 6.1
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


# --- Hypothesis strategies ---

# Generate valid IPv4 addresses (dotted-quad, no CIDR)
ipv4_address = st.tuples(
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}")

# Generate valid IPv4 with CIDR prefix for host_ip field
cidr_prefix = st.integers(min_value=0, max_value=32)
ip_with_cidr = st.tuples(ipv4_address, cidr_prefix).map(lambda t: f"{t[0]}/{t[1]}")

# Safe text for config string values
safe_text = st.text(
    alphabet=st.characters(whitelist_categories=("L", "N", "P"), max_codepoint=127),
    min_size=0,
    max_size=50,
)

# Config strategy: storage_backend is always "nfs", nfs_server_ip is a random valid IPv4
nfs_config = st.fixed_dictionaries(
    {
        "storage_backend": st.just("nfs"),
        "nfs_server_ip": ipv4_address,
        "cluster_name": safe_text,
        "storage_separate": st.booleans(),
        "mgmt_bond": st.booleans(),
        "storage_bond": st.booleans(),
        "bond_mode": safe_text,
        "ceph_public_network": safe_text,
        "host_ip": ip_with_cidr,
        "primary_dns": safe_text,
        "secondary_dns": safe_text,
    },
    optional={
        "mgmt_bridge_name": safe_text,
        "storage_bridge_name": safe_text,
        "mgmt_bond_name": safe_text,
        "storage_bond_name": safe_text,
    },
)


# --- Property test ---


@given(config=nfs_config)
@settings(max_examples=100)
def test_property5_topology_response_includes_nfs_fields(config):
    """
    **Validates: Requirements 6.1**

    For any config with storage_backend="nfs" and a valid nfs_server_ip,
    calling _build_topology_response (with load_config mocked) produces a
    response that contains storage_backend="nfs" and nfs_server_ip matching
    the config value.
    """
    # Feature: nfs-storage-backend, Property 5: Cluster API topology response includes NFS fields
    api = ClusterAPI.__new__(ClusterAPI)

    with patch.object(_cluster_api_module, "load_config", return_value=config):
        response = api._build_topology_response()

    # The response must contain storage_backend set to "nfs"
    assert "storage_backend" in response
    assert response["storage_backend"] == "nfs"

    # The response must contain nfs_server_ip matching the config value
    assert "nfs_server_ip" in response
    assert response["nfs_server_ip"] == config["nfs_server_ip"]
