"""
Unit tests for the cluster config fetcher module.

Tests cover:
- fetch_cluster_config returns error on connection timeout (mock HTTP)
- fetch_cluster_config returns error on HTTP 503 response
- fetch_cluster_config returns success with valid topology on valid response
- validate_topology returns (False, ...) when required fields are missing
- validate_topology returns (True, "") when all required fields are present

Validates: Requirements 2.2, 3.1, 3.3, 6.2
"""

import importlib.util
import io
import json
import os
import urllib.error
import urllib.request
from unittest.mock import patch, MagicMock

import pytest

# Direct file-based import to avoid namespace conflicts
_cluster_config_path = os.path.join(
    os.path.dirname(__file__), "..", "tui", "src", "cluster_config.py"
)
_spec = importlib.util.spec_from_file_location("tui_cluster_config", _cluster_config_path)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
fetch_cluster_config = _mod.fetch_cluster_config
validate_topology = _mod.validate_topology
REQUIRED_TOPOLOGY_FIELDS = _mod.REQUIRED_TOPOLOGY_FIELDS


VALID_TOPOLOGY = {
    "version": 1,
    "cluster_name": "test-cluster",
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
    "mgmt_server_ip": "192.168.1.10",
    "primary_dns": "8.8.8.8",
}


class TestFetchClusterConfig:
    """Tests for fetch_cluster_config function."""

    def test_returns_error_on_connection_timeout(self):
        """fetch_cluster_config returns ok=False when management node is unreachable."""
        with patch.object(urllib.request, "urlopen", side_effect=urllib.error.URLError("timed out")):
            result = fetch_cluster_config("10.0.0.1", port=8199)

        assert result["ok"] is False
        assert "Could not contact management node at 10.0.0.1:8199" in result["error"]

    def test_returns_error_on_http_503(self):
        """fetch_cluster_config returns ok=False with status code on HTTP 503."""
        error_body = b'{"error": "Configuration not available"}'
        http_error = urllib.error.HTTPError(
            url="http://10.0.0.1:8199/api/v1/cluster-config",
            code=503,
            msg="Service Unavailable",
            hdrs={},
            fp=io.BytesIO(error_body),
        )
        with patch.object(urllib.request, "urlopen", side_effect=http_error):
            result = fetch_cluster_config("10.0.0.1", port=8199)

        assert result["ok"] is False
        assert "503" in result["error"]
        assert "Management node returned error" in result["error"]

    def test_returns_topology_on_valid_response(self):
        """fetch_cluster_config returns ok=True with parsed topology on success."""
        response_body = json.dumps(VALID_TOPOLOGY).encode("utf-8")
        mock_response = MagicMock()
        mock_response.read.return_value = response_body
        mock_response.__enter__ = lambda s: s
        mock_response.__exit__ = MagicMock(return_value=False)

        with patch.object(urllib.request, "urlopen", return_value=mock_response):
            result = fetch_cluster_config("192.168.1.10", port=8199)

        assert result["ok"] is True
        assert result["topology"] == VALID_TOPOLOGY
        assert result["topology"]["cluster_name"] == "test-cluster"
        assert result["topology"]["version"] == 1


class TestValidateTopology:
    """Tests for validate_topology function."""

    def test_returns_false_when_fields_missing(self):
        """validate_topology returns (False, ...) when required fields are missing."""
        valid, msg = validate_topology({})

        assert valid is False
        assert "missing fields:" in msg
        # All required fields should be listed as missing
        for field in REQUIRED_TOPOLOGY_FIELDS:
            assert field in msg

    def test_returns_true_when_all_fields_present(self):
        """validate_topology returns (True, '') when all required fields are present."""
        valid, msg = validate_topology(VALID_TOPOLOGY)

        assert valid is True
        assert msg == ""
