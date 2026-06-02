# Feature: nfs-storage-backend, Property 6: Join config merge propagates NFS server IP
"""
Property-based test: Join config merge propagates NFS server IP.

For any topology dict containing storage_backend: "nfs" and a valid nfs_server_ip,
and any node config dict (that does not overwrite NFS keys), merge_join_config(topology,
node_config) should produce a merged dict that contains both storage_backend: "nfs"
and the original nfs_server_ip value.

**Validates: Requirements 6.2**
"""

import importlib
import importlib.util
import os
import sys
from unittest.mock import MagicMock

from hypothesis import given, settings
from hypothesis import strategies as st

# ---------------------------------------------------------------------------
# Stub out psutil so we can import wizard without system dependencies
# ---------------------------------------------------------------------------
if "psutil" not in sys.modules:
    sys.modules["psutil"] = MagicMock()

# ---------------------------------------------------------------------------
# Import merge_join_config from tui/src/wizard.py using importlib to avoid
# namespace conflicts with vcontroller/src on sys.path.
# ---------------------------------------------------------------------------
_tui_dir = os.path.join(os.path.dirname(__file__), "..", "tui")
if _tui_dir not in sys.path:
    sys.path.insert(0, os.path.abspath(_tui_dir))

_saved_src = sys.modules.pop("src", None)
_saved_src_submodules = {k: v for k, v in sys.modules.items() if k.startswith("src.")}
for k in _saved_src_submodules:
    sys.modules.pop(k, None)

from src.wizard import merge_join_config

if _saved_src is not None:
    sys.modules["src"] = _saved_src
for _k, _v in _saved_src_submodules.items():
    sys.modules[_k] = _v

# ---------------------------------------------------------------------------
# Hypothesis strategies
# ---------------------------------------------------------------------------

# Valid IPv4 address strings
valid_ipv4 = st.tuples(
    st.integers(min_value=1, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=1, max_value=254),
).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}")

# Short identifier strings for names / misc topology values
name_str = st.text(
    alphabet=st.characters(whitelist_categories=("L", "N"), max_codepoint=127),
    min_size=1,
    max_size=20,
)

# Valid CIDR strings
valid_cidr = st.tuples(valid_ipv4, st.integers(min_value=0, max_value=32)).map(
    lambda t: f"{t[0]}/{t[1]}"
)

# Bond mode choices
bond_modes = st.sampled_from(["active-backup", "balance-rr", "balance-xor", "802.3ad"])


def nfs_topology_strategy():
    """Generate random valid topology dicts with storage_backend='nfs' and NFS fields."""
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
        "storage_backend": st.just("nfs"),
        "nfs_server_ip": valid_ipv4,
        "ceph_public_network": valid_cidr,
        "mgmt_server_ip": valid_ipv4,
        "primary_dns": valid_ipv4,
        "secondary_dns": valid_ipv4,
    })


def node_config_strategy():
    """Generate random node config dicts that do NOT contain NFS keys.

    Keys like storage_backend and nfs_server_ip are excluded so they
    cannot accidentally overwrite the topology values during merge.
    """
    # Avoid keys that would collide with NFS fields under test
    _reserved = {"storage_backend", "nfs_server_ip", "version"}
    safe_key = name_str.filter(lambda k: k not in _reserved)

    return st.fixed_dictionaries({
        "host_ip": valid_cidr,
        "host_prefix": st.integers(min_value=8, max_value=30),
        "host_gw": valid_ipv4,
        "mgmt_interfaces": st.lists(name_str, min_size=1, max_size=4),
    })


# ---------------------------------------------------------------------------
# Property test
# ---------------------------------------------------------------------------


@given(
    topology=nfs_topology_strategy(),
    node_config=node_config_strategy(),
)
@settings(max_examples=100)
def test_property6_join_merge_preserves_nfs_fields(topology, node_config):
    """
    **Validates: Requirements 6.2**

    For any topology dict with storage_backend='nfs' and a valid nfs_server_ip,
    and any node config dict (without NFS keys), merge_join_config produces a
    merged dict that preserves storage_backend='nfs' and the original
    nfs_server_ip value.
    """
    original_nfs_ip = topology["nfs_server_ip"]

    merged = merge_join_config(topology, node_config)

    # NFS storage backend must be preserved
    assert merged.get("storage_backend") == "nfs", (
        f"Expected storage_backend='nfs', got {merged.get('storage_backend')!r}"
    )

    # NFS server IP must match the topology value
    assert merged.get("nfs_server_ip") == original_nfs_ip, (
        f"Expected nfs_server_ip={original_nfs_ip!r}, "
        f"got {merged.get('nfs_server_ip')!r}"
    )
