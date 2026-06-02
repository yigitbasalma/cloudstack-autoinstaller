"""
Unit tests for validation functions in tui/src/validation.py.

Tests cover:
- validate_ip_in_subnet returns True for IP within subnet
- validate_ip_in_subnet returns False for IP outside subnet
- validate_same_subnet returns True for IPs in same subnet
- validate_same_subnet returns False for IPs in different subnets
- Storage IP outside ceph_public_network is rejected

Validates: Requirements 4.1, 4.2, 4.3, 4.4, 4.5
"""

import importlib.util
import os

import pytest

# Direct file-based import to avoid namespace conflicts
_validation_path = os.path.join(
    os.path.dirname(__file__), "..", "tui", "src", "validation.py"
)
_spec = importlib.util.spec_from_file_location("tui_validation", _validation_path)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
validate_ip_in_subnet = _mod.validate_ip_in_subnet
validate_same_subnet = _mod.validate_same_subnet


class TestValidateIpInSubnet:
    """Tests for validate_ip_in_subnet function."""

    def test_ip_within_subnet_returns_true(self):
        """validate_ip_in_subnet returns True when IP is inside the CIDR range."""
        assert validate_ip_in_subnet("10.0.0.5", "10.0.0.0/24") is True

    def test_ip_outside_subnet_returns_false(self):
        """validate_ip_in_subnet returns False when IP is outside the CIDR range."""
        assert validate_ip_in_subnet("10.0.1.5", "10.0.0.0/24") is False

    def test_invalid_ip_returns_false(self):
        """validate_ip_in_subnet returns False for invalid IP input."""
        assert validate_ip_in_subnet("not-an-ip", "10.0.0.0/24") is False

    def test_invalid_cidr_returns_false(self):
        """validate_ip_in_subnet returns False for invalid CIDR input."""
        assert validate_ip_in_subnet("10.0.0.5", "bad-cidr") is False


class TestValidateSameSubnet:
    """Tests for validate_same_subnet function."""

    def test_same_subnet_returns_true(self):
        """validate_same_subnet returns True when both IPs share the same subnet."""
        assert validate_same_subnet("192.168.1.5/24", "192.168.1.1") is True

    def test_different_subnet_returns_false(self):
        """validate_same_subnet returns False when IPs are in different subnets."""
        assert validate_same_subnet("192.168.1.5/24", "10.0.0.1") is False

    def test_invalid_cidr_input_returns_false(self):
        """validate_same_subnet returns False for invalid ip_cidr input."""
        assert validate_same_subnet("garbage", "192.168.1.1") is False

    def test_invalid_gateway_returns_false(self):
        """validate_same_subnet returns False for invalid gateway input."""
        assert validate_same_subnet("192.168.1.5/24", "not-valid") is False


class TestStorageIpCephNetworkValidation:
    """Test that storage IP outside ceph_public_network is rejected."""

    def test_storage_ip_inside_ceph_network_accepted(self):
        """Storage IP within ceph_public_network passes validation."""
        ceph_public_network = "10.0.0.0/24"
        storage_ip = "10.0.0.50"
        assert validate_ip_in_subnet(storage_ip, ceph_public_network) is True

    def test_storage_ip_outside_ceph_network_rejected(self):
        """Storage IP outside ceph_public_network is rejected by validation."""
        ceph_public_network = "10.0.0.0/24"
        storage_ip = "192.168.1.50"
        assert validate_ip_in_subnet(storage_ip, ceph_public_network) is False
