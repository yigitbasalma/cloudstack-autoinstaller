"""
Unit tests for new HA Config Sync API endpoints in ClusterAPI.

Tests cover:
- ha-status returns 503 when config missing (Req 1.4)
- ha-config returns 503 when config missing (Req 2.3)
- vm-placement returns empty list when no placements (Req 4.2)
- follower-nodes returns empty list when no nodes (Req 5.2)

Validates: Requirements 1.4, 2.3, 4.2, 5.2
"""

import importlib.util
import json
import os
import sys
from unittest.mock import patch

import pytest

# Add vcontroller to sys.path and clear cached src modules to avoid
# namespace collision with tui/src when running the full test suite.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))
for _k in list(sys.modules.keys()):
    if _k.startswith("src.") or _k == "src":
        sys.modules.pop(_k, None)

# Use importlib for direct file-based import (same pattern as test_cluster_api.py)
_cluster_api_path = os.path.join(
    os.path.dirname(__file__), "..", "vcontroller", "src", "cluster_api.py"
)
_spec = importlib.util.spec_from_file_location("vc_cluster_api_ha", _cluster_api_path)
_cluster_api_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_cluster_api_mod)
ClusterAPI = _cluster_api_mod.ClusterAPI
ConfigNotAvailableError = _cluster_api_mod.ConfigNotAvailableError


class TestHaStatusEndpoint:
    """Tests for the /api/v1/ha-status endpoint builder."""

    def test_returns_503_when_config_missing(self):
        """ha-status raises ConfigNotAvailableError when load_config returns None.

        Validates: Requirement 1.4
        """
        api = ClusterAPI()
        with patch.object(_cluster_api_mod, "load_config", return_value=None):
            with pytest.raises(ConfigNotAvailableError):
                api._build_ha_status_response()


class TestHaConfigEndpoint:
    """Tests for the /api/v1/ha-config endpoint builder."""

    def test_returns_503_when_config_missing(self):
        """ha-config raises ConfigNotAvailableError when load_config returns None.

        Validates: Requirement 2.3
        """
        api = ClusterAPI()
        with patch.object(_cluster_api_mod, "load_config", return_value=None):
            with pytest.raises(ConfigNotAvailableError):
                api._build_ha_config_response()


class TestVmPlacementEndpoint:
    """Tests for the /api/v1/vm-placement endpoint builder."""

    def test_returns_empty_list_when_no_placements(self):
        """vm-placement returns empty placements list when no registry is set.

        Validates: Requirement 4.2
        """
        api = ClusterAPI(vm_placement_registry=None)
        result = api._build_vm_placement_response()
        assert result == {"placements": []}


class TestFollowerNodesEndpoint:
    """Tests for the /api/v1/follower-nodes endpoint builder."""

    def test_returns_empty_list_when_no_nodes(self):
        """follower-nodes returns empty nodes list when no coordinator is set.

        Validates: Requirement 5.2
        """
        api = ClusterAPI(cluster_coordinator=None)
        result = api._build_follower_nodes_response()
        assert result == {"nodes": []}


# ---------------------------------------------------------------------------
# Import ha_config_sync module for HAConfigPoller tests
# ---------------------------------------------------------------------------
_ha_config_sync_path = os.path.join(
    os.path.dirname(__file__), "..", "vcontroller", "src", "ha_config_sync.py"
)
_ha_spec = importlib.util.spec_from_file_location(
    "vc_ha_config_sync", _ha_config_sync_path
)
_ha_config_sync_mod = importlib.util.module_from_spec(_ha_spec)
_ha_spec.loader.exec_module(_ha_config_sync_mod)
HAConfigPoller = _ha_config_sync_mod.HAConfigPoller


class TestHAConfigPollerFetchesOnVersionChange:
    """Test that the poller fetches full config when config_version changes.

    Validates: Requirement 7.2
    """

    def test_fetches_full_config_when_version_changes(self):
        """When _fetch_ha_status returns a new config_version,
        _fetch_ha_config should be called."""
        callback = patch.object(
            _ha_config_sync_mod, "save_config"
        ).start()

        poller = HAConfigPoller(
            coordinator_ip="10.0.0.1",
            poll_interval=0.1,
            on_config_changed=lambda cfg: None,
        )

        status_response = {"ha_mode": True, "ha_vip": "10.0.0.100", "config_version": "abc123"}
        ha_config_response = {
            "ha_mode": True,
            "ha_vip": "10.0.0.100",
            "ha_mgmt_ips": ["10.0.0.1"],
            "ha_mysql_ips": ["10.0.0.2"],
            "ha_haproxy_ips": ["10.0.0.3"],
            "config_version": "abc123",
        }

        with patch.object(poller, "_fetch_ha_status", return_value=status_response) as mock_status, \
             patch.object(poller, "_fetch_ha_config", return_value=ha_config_response) as mock_config, \
             patch.object(_ha_config_sync_mod, "load_config", return_value={}), \
             patch.object(_ha_config_sync_mod, "save_config"):
            poller.start()
            import time
            time.sleep(0.5)
            poller.stop()

        mock_status.assert_called()
        mock_config.assert_called()
        patch.stopall()


class TestHAConfigPollerSurvivesUnreachable:
    """Test that the poller continues when coordinator is unreachable.

    Validates: Requirement 7.3
    """

    def test_poller_survives_coordinator_unreachable(self):
        """When _fetch_ha_status returns None (coordinator unreachable),
        the poller should continue without crashing."""
        poller = HAConfigPoller(
            coordinator_ip="10.0.0.1",
            poll_interval=0.1,
        )

        with patch.object(poller, "_fetch_ha_status", return_value=None) as mock_status:
            poller.start()
            import time
            time.sleep(0.4)
            poller.stop()

        # Poller polled multiple times without crashing
        assert mock_status.call_count >= 2


class TestHAConfigPollerStopsCleanly:
    """Test that stop() causes the poller thread to terminate.

    Validates: Requirement 7.4
    """

    def test_stop_terminates_thread(self):
        """After stop(), the poller thread should no longer be alive."""
        poller = HAConfigPoller(
            coordinator_ip="10.0.0.1",
            poll_interval=0.1,
        )

        with patch.object(poller, "_fetch_ha_status", return_value=None):
            poller.start()
            assert poller._thread is not None
            assert poller._thread.is_alive()
            poller.stop()

        assert poller._thread is None


class TestHAConfigPollerActivationCallback:
    """Test that HA activation (ha_mode=True) triggers on_config_changed.

    Validates: Requirement 8.2
    """

    def test_ha_activation_triggers_callback(self):
        """When HA config with ha_mode=True is applied, the
        on_config_changed callback should be invoked."""
        callback_called = []

        def on_changed(cfg):
            callback_called.append(cfg)

        poller = HAConfigPoller(
            coordinator_ip="10.0.0.1",
            poll_interval=0.1,
            on_config_changed=on_changed,
        )

        status_response = {"ha_mode": True, "ha_vip": "10.0.0.100", "config_version": "v1"}
        ha_config_response = {
            "ha_mode": True,
            "ha_vip": "10.0.0.100",
            "ha_mgmt_ips": ["10.0.0.1"],
            "ha_mysql_ips": ["10.0.0.2"],
            "ha_haproxy_ips": ["10.0.0.3"],
            "config_version": "v1",
        }

        with patch.object(poller, "_fetch_ha_status", return_value=status_response), \
             patch.object(poller, "_fetch_ha_config", return_value=ha_config_response), \
             patch.object(_ha_config_sync_mod, "load_config", return_value={}), \
             patch.object(_ha_config_sync_mod, "save_config"):
            poller.start()
            import time
            time.sleep(0.5)
            poller.stop()

        assert len(callback_called) >= 1
        # The callback should receive a config with ha_mode=True
        assert callback_called[0]["ha_mode"] is True
        assert callback_called[0]["mgmt_server"] == "10.0.0.100"


class TestHAConfigPollerDeactivationCallback:
    """Test that HA deactivation (ha_mode=False) triggers on_config_changed.

    Validates: Requirement 8.4
    """

    def test_ha_deactivation_triggers_callback(self):
        """When HA config with ha_mode=False is applied, the
        on_config_changed callback should be invoked with deactivated config."""
        callback_called = []

        def on_changed(cfg):
            callback_called.append(cfg)

        poller = HAConfigPoller(
            coordinator_ip="10.0.0.1",
            poll_interval=0.1,
            on_config_changed=on_changed,
        )

        status_response = {"ha_mode": False, "ha_vip": "", "config_version": "v2"}
        ha_config_response = {
            "ha_mode": False,
            "ha_vip": "",
            "ha_mgmt_ips": [],
            "ha_mysql_ips": [],
            "ha_haproxy_ips": [],
            "config_version": "v2",
        }

        # Simulate a previously-activated local config
        local_config = {
            "ha_mode": True,
            "ha_vip": "10.0.0.100",
            "ha_mgmt_ips": ["10.0.0.1"],
            "ha_mysql_ips": ["10.0.0.2"],
            "ha_haproxy_ips": ["10.0.0.3"],
            "mgmt_server": "10.0.0.100",
        }

        with patch.object(poller, "_fetch_ha_status", return_value=status_response), \
             patch.object(poller, "_fetch_ha_config", return_value=ha_config_response), \
             patch.object(_ha_config_sync_mod, "load_config", return_value=local_config), \
             patch.object(_ha_config_sync_mod, "save_config"):
            poller.start()
            import time
            time.sleep(0.5)
            poller.stop()

        assert len(callback_called) >= 1
        # The callback should receive a config with ha_mode=False and mgmt_server restored
        assert callback_called[0]["ha_mode"] is False
        assert callback_called[0]["mgmt_server"] == "10.0.0.1"
        assert "ha_vip" not in callback_called[0]
