"""
Unit tests for the Cluster API module.

Tests cover:
- HTTP 503 with JSON error when config file is missing
- HTTP 200 with valid JSON topology when config exists
- HTTP 404 for unknown paths
- Response includes version field set to 1

Validates: Requirements 1.1, 1.2, 1.4, 1.5, 3.1, 3.2, 3.3
"""

import importlib.util
import json
import os
import sys
import time
import urllib.request
import urllib.error
from unittest.mock import patch

import pytest

# Add vcontroller to sys.path so internal `from src.config import ...` resolves
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))

# Use importlib for direct file-based import to avoid namespace conflict with tui/src
_cluster_api_path = os.path.join(
    os.path.dirname(__file__), "..", "vcontroller", "src", "cluster_api.py"
)
_spec = importlib.util.spec_from_file_location("vc_cluster_api", _cluster_api_path)
_cluster_api_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_cluster_api_mod)
ClusterAPI = _cluster_api_mod.ClusterAPI

VALID_CONFIG = {
    "mode": "create",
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
    "host_ip": "192.168.1.10/24",
    "mgmt_ip": "192.168.1.10",
    "primary_dns": "8.8.8.8",
    "secondary_dns": "8.8.4.4",
}


def _find_free_port():
    """Find a free TCP port to avoid conflicts."""
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("", 0))
        return s.getsockname()[1]


class TestClusterAPI:
    """Unit tests for ClusterAPI HTTP server."""

    def setup_method(self):
        """Start a ClusterAPI server on a random port before each test."""
        self.port = _find_free_port()
        self.api = ClusterAPI(host="127.0.0.1", port=self.port)

    def teardown_method(self):
        """Stop the server after each test."""
        self.api.stop()

    def _get(self, path):
        """Make a GET request and return (status_code, body_bytes, headers)."""
        url = f"http://127.0.0.1:{self.port}{path}"
        req = urllib.request.Request(url)
        try:
            resp = urllib.request.urlopen(req, timeout=5)
            return resp.status, resp.read(), resp.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers

    @patch.object(_cluster_api_mod, "audit_logger")
    def test_returns_503_when_config_missing(self, mock_audit):
        """API returns HTTP 503 with JSON error when config file is missing."""
        with patch.object(_cluster_api_mod, "load_config", return_value=None):
            self.api = ClusterAPI(host="127.0.0.1", port=self.port)
            self.api.start()
            time.sleep(0.1)

            status, body, _ = self._get("/api/v1/cluster-config")

        assert status == 503
        data = json.loads(body)
        assert "error" in data
        assert data["error"] == "Configuration not available"

    @patch.object(_cluster_api_mod, "audit_logger")
    def test_returns_200_with_valid_topology(self, mock_audit):
        """API returns HTTP 200 with valid JSON topology when config exists."""
        with patch.object(_cluster_api_mod, "load_config", return_value=VALID_CONFIG):
            self.api = ClusterAPI(host="127.0.0.1", port=self.port)
            self.api.start()
            time.sleep(0.1)

            status, body, _ = self._get("/api/v1/cluster-config")

        assert status == 200
        data = json.loads(body)
        assert data["cluster_name"] == "test-cluster"
        assert data["storage_separate"] is True
        assert data["mgmt_bond"] is True
        assert data["mgmt_ip"] == "192.168.1.10"

    @patch.object(_cluster_api_mod, "audit_logger")
    def test_returns_404_for_unknown_path(self, mock_audit):
        """API returns HTTP 404 for unknown paths."""
        with patch.object(_cluster_api_mod, "load_config", return_value=VALID_CONFIG):
            self.api = ClusterAPI(host="127.0.0.1", port=self.port)
            self.api.start()
            time.sleep(0.1)

            status, _, _ = self._get("/some/other/path")

        assert status == 404

    @patch.object(_cluster_api_mod, "audit_logger")
    def test_response_includes_version_field(self, mock_audit):
        """Response includes version field set to 1."""
        with patch.object(_cluster_api_mod, "load_config", return_value=VALID_CONFIG):
            self.api = ClusterAPI(host="127.0.0.1", port=self.port)
            self.api.start()
            time.sleep(0.1)

            status, body, _ = self._get("/api/v1/cluster-config")

        assert status == 200
        data = json.loads(body)
        assert "version" in data
        assert data["version"] == 1
