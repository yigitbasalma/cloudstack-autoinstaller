"""Unit tests for merge_ha_config in ha_collector.

Requirements: 4.1, 4.2, 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.7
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

from src.ha_collector import merge_ha_config


def _sample_existing_config(storage_separate=False):
    """Return a representative standalone config dict."""
    return {
        "mode": "create",
        "cluster_name": "cloudstack-prod",
        "ha_mode": False,
        "host_ip": "192.168.1.1",
        "mgmt_ip": "192.168.1.10",
        "db_host": "192.168.1.11",
        "mysql_ip": "192.168.1.11",
        "storage_separate": storage_separate,
        "storage_backend": "ceph",
        "ceph_public_network": "10.0.0.0/24",
        "db_mode": "auto",
        "mgmt_bond": True,
        "bond_mode": "active-backup",
    }


def _sample_ha_config(with_storage=False):
    """Return a representative HA config dict as returned by collect_ha_config."""
    ha = {
        "ha_mgmt_ips": ["192.168.1.10", "192.168.1.12", "192.168.1.13"],
        "ha_mysql_ips": ["192.168.1.11", "192.168.1.14", "192.168.1.15"],
        "ha_haproxy_ips": ["192.168.1.20", "192.168.1.21"],
        "ha_vip": "192.168.1.100",
    }
    if with_storage:
        ha["ha_storage_ips"] = ["10.0.0.10", "10.0.0.12", "10.0.0.13"]
    return ha


class TestMergeHaConfig:
    """Tests for merge_ha_config."""

    def test_ha_mode_set_to_true(self):
        """Validates: Requirement 6.1 — ha_mode is set to True."""
        existing = _sample_existing_config()
        ha = _sample_ha_config()
        merged = merge_ha_config(existing, ha)
        assert merged["ha_mode"] is True

    def test_ha_mgmt_ips_stored(self):
        """Validates: Requirement 6.2 — ha_mgmt_ips stored as list of 3."""
        existing = _sample_existing_config()
        ha = _sample_ha_config()
        merged = merge_ha_config(existing, ha)
        assert merged["ha_mgmt_ips"] == ["192.168.1.10", "192.168.1.12", "192.168.1.13"]
        assert len(merged["ha_mgmt_ips"]) == 3

    def test_ha_mysql_ips_stored(self):
        """Validates: Requirement 6.3 — ha_mysql_ips stored as list of 3."""
        existing = _sample_existing_config()
        ha = _sample_ha_config()
        merged = merge_ha_config(existing, ha)
        assert merged["ha_mysql_ips"] == ["192.168.1.11", "192.168.1.14", "192.168.1.15"]
        assert len(merged["ha_mysql_ips"]) == 3

    def test_ha_storage_ips_present_when_storage_separate(self):
        """Validates: Requirement 6.4 — ha_storage_ips stored when storage_separate is True."""
        existing = _sample_existing_config(storage_separate=True)
        ha = _sample_ha_config(with_storage=True)
        merged = merge_ha_config(existing, ha)
        assert merged["ha_storage_ips"] == ["10.0.0.10", "10.0.0.12", "10.0.0.13"]
        assert len(merged["ha_storage_ips"]) == 3

    def test_ha_storage_ips_absent_when_no_separate_storage(self):
        """Validates: Requirement 6.4 — ha_storage_ips absent when storage_separate is False."""
        existing = _sample_existing_config(storage_separate=False)
        ha = _sample_ha_config(with_storage=False)
        merged = merge_ha_config(existing, ha)
        assert "ha_storage_ips" not in merged

    def test_ha_haproxy_ips_stored(self):
        """Validates: Requirement 6.5 — ha_haproxy_ips stored as list of 2."""
        existing = _sample_existing_config()
        ha = _sample_ha_config()
        merged = merge_ha_config(existing, ha)
        assert merged["ha_haproxy_ips"] == ["192.168.1.20", "192.168.1.21"]
        assert len(merged["ha_haproxy_ips"]) == 2

    def test_ha_vip_stored_as_string(self):
        """Validates: Requirement 6.6 — ha_vip stored as string."""
        existing = _sample_existing_config()
        ha = _sample_ha_config()
        merged = merge_ha_config(existing, ha)
        assert merged["ha_vip"] == "192.168.1.100"
        assert isinstance(merged["ha_vip"], str)

    def test_existing_keys_preserved(self):
        """Validates: Requirement 6.7 — all pre-existing keys retained."""
        existing = _sample_existing_config()
        ha = _sample_ha_config()
        merged = merge_ha_config(existing, ha)
        for key in existing:
            assert key in merged, f"existing key '{key}' missing from merged config"

    def test_db_host_updated_to_vip(self):
        """Validates: Requirement 4.1 — db_host updated to VIP."""
        existing = _sample_existing_config()
        ha = _sample_ha_config()
        merged = merge_ha_config(existing, ha)
        assert merged["db_host"] == "192.168.1.100"

    def test_existing_config_not_mutated(self):
        """Validates: Requirement 4.2 — inputs not mutated."""
        existing = _sample_existing_config()
        ha = _sample_ha_config()
        existing_copy = dict(existing)
        ha_copy = {k: list(v) if isinstance(v, list) else v for k, v in ha.items()}
        merge_ha_config(existing, ha)
        assert existing == existing_copy
        assert ha == ha_copy

    def test_ha_config_not_mutated(self):
        """Validates: Requirement 4.2 — ha_config input not mutated."""
        existing = _sample_existing_config()
        ha = _sample_ha_config()
        original_mgmt = list(ha["ha_mgmt_ips"])
        merged = merge_ha_config(existing, ha)
        # Mutating the merged list should not affect the input
        merged["ha_mgmt_ips"].append("10.10.10.10")
        assert ha["ha_mgmt_ips"] == original_mgmt

    def test_existing_non_ha_values_unchanged(self):
        """Validates: Requirement 6.7 — non-HA key values are unchanged."""
        existing = _sample_existing_config()
        ha = _sample_ha_config()
        merged = merge_ha_config(existing, ha)
        assert merged["cluster_name"] == "cloudstack-prod"
        assert merged["mgmt_ip"] == "192.168.1.10"
        assert merged["storage_backend"] == "ceph"
        assert merged["db_mode"] == "auto"
        assert merged["mode"] == "create"
