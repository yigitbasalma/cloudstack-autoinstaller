"""Unit tests for wizard merge logic (merge_join_config).

Requirements: 5.1, 5.3, 5.4
"""

import os
import sys
from unittest.mock import MagicMock

# Stub psutil before any tui imports
if "psutil" not in sys.modules:
    sys.modules["psutil"] = MagicMock()

_tui_dir = os.path.join(os.path.dirname(__file__), "..", "tui")
sys.path.insert(0, os.path.abspath(_tui_dir))

# Clear any cached src modules so we get the tui versions
for k in list(sys.modules.keys()):
    if k.startswith("src.") or k == "src":
        sys.modules.pop(k, None)

from src.wizard import merge_join_config


def _sample_topology():
    """Return a representative Cluster_Topology dict."""
    return {
        "version": 1,
        "cluster_name": "cloudstack-prod",
        "storage_separate": True,
        "mgmt_bond": True,
        "storage_bond": False,
        "bond_mode": "active-backup",
        "mgmt_bridge_name": "mgmtbr0",
        "storage_bridge_name": "storagebr0",
        "mgmt_bond_name": "bond-mgmt",
        "storage_bond_name": "bond-storage",
        "storage_backend": "ceph",
        "ceph_public_network": "10.0.0.0/24",
        "mgmt_ip": "192.168.1.10",
        "primary_dns": "8.8.8.8",
        "secondary_dns": "8.8.4.4",
    }


def _sample_node_config():
    """Return a representative Node_Config dict."""
    return {
        "host_ip": "192.168.1.50",
        "host_prefix": 24,
        "host_gw": "192.168.1.1",
        "mgmt_interfaces": ["eno1", "eno2"],
    }


class TestMergeJoinConfig:
    """Tests for merge_join_config."""

    def test_merged_config_has_mode_join_and_mgmt_server(self):
        """Merged config includes mode: join and is_master: False."""
        topology = _sample_topology()
        node_config = _sample_node_config()
        merged = merge_join_config(topology, node_config)

        assert merged["mode"] == "join"
        assert merged["is_master"] is False

    def test_merged_config_contains_all_topology_and_node_keys(self):
        """Merged config contains all topology keys (except version) and all node config keys."""
        topology = _sample_topology()
        node_config = _sample_node_config()
        merged = merge_join_config(topology, node_config)

        # Every topology key except 'version' must be present
        for key in topology:
            if key == "version":
                assert "version" not in merged
            else:
                assert key in merged, f"topology key '{key}' missing from merged config"

        # Every node_config key must be present
        for key in node_config:
            assert key in merged, f"node_config key '{key}' missing from merged config"

    def test_storage_fields_excluded_when_storage_separate_false(self):
        """Storage fields are excluded when storage_separate is false.

        When storage_separate is false the wizard never collects storage_ip,
        storage_gw, or storage_interfaces, so they should not appear in the
        merged config.
        """
        topology = _sample_topology()
        topology["storage_separate"] = False

        # Node config without any storage fields (wizard skips them)
        node_config = _sample_node_config()

        merged = merge_join_config(topology, node_config)

        assert merged["storage_separate"] is False
        assert "storage_ip" not in merged
        assert "storage_gw" not in merged
        assert "storage_interfaces" not in merged
