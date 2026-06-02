"""
Unit tests for ClusterCoordinator.

Validates: Requirements 1.1, 1.2, 1.5, 5.3, 8.1, 8.2, 8.3
"""

import importlib.util
import os
import sys
import tempfile
import time
from unittest.mock import MagicMock, patch

import pytest

# Add vcontroller to sys.path so internal imports resolve
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))

_mod_path = os.path.join(
    os.path.dirname(__file__), "..", "vcontroller", "src", "cluster_coordinator.py"
)
_spec = importlib.util.spec_from_file_location("vc_cluster_coordinator", _mod_path)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
ClusterCoordinator = _mod.ClusterCoordinator


class TestCoordinatorModeInit:
    """Coordinator mode (is_master=True) initialization."""

    def test_coordinator_creates_heartbeat_server(self):
        """Coordinator should create a HeartbeatServer. (Req 1.1)"""
        with patch.object(_mod, "HeartbeatServer") as mock_hbs:
            mock_hbs.return_value = MagicMock()
            coord = ClusterCoordinator(
                local_ip="10.0.0.1",
                is_master=True,
                membership_file=os.path.join(
                    tempfile.mkdtemp(), "members.json"
                ),
            )
            mock_hbs.assert_called_once()
            mock_hbs.return_value.start.assert_called_once()
            coord.stop()

    def test_coordinator_creates_membership_registry(self):
        """Coordinator should create a MembershipRegistry. (Req 1.1)"""
        with patch.object(_mod, "HeartbeatServer") as mock_hbs:
            mock_hbs.return_value = MagicMock()
            tmpdir = tempfile.mkdtemp()
            coord = ClusterCoordinator(
                local_ip="10.0.0.1",
                is_master=True,
                membership_file=os.path.join(tmpdir, "members.json"),
            )
            assert coord._membership_registry is not None
            coord.stop()

    def test_coordinator_creates_operation_lock(self):
        """Coordinator should create an OperationLock. (Req 1.1)"""
        with patch.object(_mod, "HeartbeatServer") as mock_hbs:
            mock_hbs.return_value = MagicMock()
            coord = ClusterCoordinator(
                local_ip="10.0.0.1",
                is_master=True,
                membership_file=os.path.join(
                    tempfile.mkdtemp(), "members.json"
                ),
            )
            assert coord._operation_lock is not None
            coord.stop()

    def test_coordinator_does_not_create_heartbeat_client(self):
        """Coordinator should NOT create a HeartbeatClient. (Req 1.1)"""
        with patch.object(_mod, "HeartbeatServer") as mock_hbs:
            mock_hbs.return_value = MagicMock()
            coord = ClusterCoordinator(
                local_ip="10.0.0.1",
                is_master=True,
                membership_file=os.path.join(
                    tempfile.mkdtemp(), "members.json"
                ),
            )
            assert coord._heartbeat_client is None
            coord.stop()


class TestFollowerModeInit:
    """Follower mode (is_master=False) initialization."""

    def test_follower_creates_heartbeat_client(self):
        """Follower should create a HeartbeatClient. (Req 1.2)"""
        with patch.object(_mod, "HeartbeatClient") as mock_hbc:
            mock_hbc.return_value = MagicMock()
            coord = ClusterCoordinator(
                local_ip="10.0.0.2",
                is_master=False,
                coordinator_ip="10.0.0.1",
            )
            mock_hbc.assert_called_once()
            mock_hbc.return_value.start.assert_called_once()
            coord.stop()

    def test_follower_does_not_create_server_or_registry(self):
        """Follower should NOT create HeartbeatServer, MembershipRegistry, or OperationLock."""
        with patch.object(_mod, "HeartbeatClient") as mock_hbc:
            mock_hbc.return_value = MagicMock()
            coord = ClusterCoordinator(
                local_ip="10.0.0.2",
                is_master=False,
                coordinator_ip="10.0.0.1",
            )
            assert coord._heartbeat_server is None
            assert coord._membership_registry is None
            assert coord._operation_lock is None
            coord.stop()

    def test_follower_requires_coordinator_ip(self):
        """Follower without coordinator_ip should raise ValueError."""
        with pytest.raises(ValueError, match="coordinator_ip is required"):
            ClusterCoordinator(
                local_ip="10.0.0.2",
                is_master=False,
            )


class TestIsCoordinatorAndIsLeader:
    """is_coordinator() and is_leader() backward compat. (Req 1.5, 5.3)"""

    def test_coordinator_is_coordinator_true(self):
        """is_coordinator() returns True when is_master=True. (Req 1.5)"""
        with patch.object(_mod, "HeartbeatServer") as mock_hbs:
            mock_hbs.return_value = MagicMock()
            coord = ClusterCoordinator(
                local_ip="10.0.0.1",
                is_master=True,
                membership_file=os.path.join(
                    tempfile.mkdtemp(), "members.json"
                ),
            )
            assert coord.is_coordinator() is True
            coord.stop()

    def test_follower_is_coordinator_false(self):
        """is_coordinator() returns False when is_master=False. (Req 1.5)"""
        with patch.object(_mod, "HeartbeatClient") as mock_hbc:
            mock_hbc.return_value = MagicMock()
            coord = ClusterCoordinator(
                local_ip="10.0.0.2",
                is_master=False,
                coordinator_ip="10.0.0.1",
            )
            assert coord.is_coordinator() is False
            coord.stop()

    def test_is_leader_delegates_to_is_coordinator(self):
        """is_leader() returns same value as is_coordinator(). (Req 5.3)"""
        with patch.object(_mod, "HeartbeatServer") as mock_hbs:
            mock_hbs.return_value = MagicMock()
            coord = ClusterCoordinator(
                local_ip="10.0.0.1",
                is_master=True,
                membership_file=os.path.join(
                    tempfile.mkdtemp(), "members.json"
                ),
            )
            assert coord.is_leader() == coord.is_coordinator()
            coord.stop()

        with patch.object(_mod, "HeartbeatClient") as mock_hbc:
            mock_hbc.return_value = MagicMock()
            coord = ClusterCoordinator(
                local_ip="10.0.0.2",
                is_master=False,
                coordinator_ip="10.0.0.1",
            )
            assert coord.is_leader() == coord.is_coordinator()
            coord.stop()


class TestGetCoordinatorAddress:
    """get_coordinator_address() and get_leader() backward compat."""

    def test_coordinator_returns_local_ip(self):
        """Coordinator's address is its own IP."""
        with patch.object(_mod, "HeartbeatServer") as mock_hbs:
            mock_hbs.return_value = MagicMock()
            coord = ClusterCoordinator(
                local_ip="10.0.0.1",
                is_master=True,
                membership_file=os.path.join(
                    tempfile.mkdtemp(), "members.json"
                ),
            )
            assert coord.get_coordinator_address() == "10.0.0.1"
            coord.stop()

    def test_follower_returns_coordinator_ip(self):
        """Follower returns the coordinator's IP."""
        with patch.object(_mod, "HeartbeatClient") as mock_hbc:
            mock_hbc.return_value = MagicMock()
            coord = ClusterCoordinator(
                local_ip="10.0.0.2",
                is_master=False,
                coordinator_ip="10.0.0.1",
            )
            assert coord.get_coordinator_address() == "10.0.0.1"
            coord.stop()

    def test_get_leader_delegates(self):
        """get_leader() returns same as get_coordinator_address(). (Req 5.3)"""
        with patch.object(_mod, "HeartbeatServer") as mock_hbs:
            mock_hbs.return_value = MagicMock()
            coord = ClusterCoordinator(
                local_ip="10.0.0.1",
                is_master=True,
                membership_file=os.path.join(
                    tempfile.mkdtemp(), "members.json"
                ),
            )
            assert coord.get_leader() == coord.get_coordinator_address()
            coord.stop()


class TestMembershipDelegation:
    """Membership methods delegate to MembershipRegistry on coordinator."""

    def _make_coordinator(self):
        """Helper to create a coordinator with mocked HeartbeatServer."""
        patcher = patch.object(_mod, "HeartbeatServer")
        mock_hbs = patcher.start()
        mock_hbs.return_value = MagicMock()
        coord = ClusterCoordinator(
            local_ip="10.0.0.1",
            is_master=True,
            membership_file=os.path.join(tempfile.mkdtemp(), "members.json"),
        )
        return coord, patcher

    def test_add_vcontroller_node_on_coordinator(self):
        """add_vcontroller_node delegates to MembershipRegistry."""
        coord, patcher = self._make_coordinator()
        try:
            assert coord.add_vcontroller_node("10.0.0.2") is True
            assert "10.0.0.2" in coord.get_vcontroller_nodes()
        finally:
            coord.stop()
            patcher.stop()

    def test_add_duplicate_node(self):
        """Adding the same node twice returns False the second time."""
        coord, patcher = self._make_coordinator()
        try:
            coord.add_vcontroller_node("10.0.0.2")
            assert coord.add_vcontroller_node("10.0.0.2") is False
        finally:
            coord.stop()
            patcher.stop()

    def test_remove_vcontroller_node_on_coordinator(self):
        """remove_vcontroller_node delegates to MembershipRegistry."""
        coord, patcher = self._make_coordinator()
        try:
            coord.add_vcontroller_node("10.0.0.2")
            assert coord.remove_vcontroller_node("10.0.0.2") is True
            assert "10.0.0.2" not in coord.get_vcontroller_nodes()
        finally:
            coord.stop()
            patcher.stop()

    def test_get_vcontroller_nodes_on_coordinator(self):
        """get_vcontroller_nodes returns active nodes from registry plus coordinator itself."""
        coord, patcher = self._make_coordinator()
        try:
            coord.add_vcontroller_node("10.0.0.2")
            coord.add_vcontroller_node("10.0.0.3")
            nodes = coord.get_vcontroller_nodes()
            assert nodes == {"10.0.0.1", "10.0.0.2", "10.0.0.3"}
        finally:
            coord.stop()
            patcher.stop()

    def test_membership_noop_on_follower(self):
        """Membership methods are no-ops on follower."""
        with patch.object(_mod, "HeartbeatClient") as mock_hbc:
            mock_hbc.return_value = MagicMock()
            coord = ClusterCoordinator(
                local_ip="10.0.0.2",
                is_master=False,
                coordinator_ip="10.0.0.1",
            )
            assert coord.add_vcontroller_node("10.0.0.3") is False
            assert coord.remove_vcontroller_node("10.0.0.3") is False
            assert coord.get_vcontroller_nodes() == set()
            coord.stop()


class TestOperationLockDelegation:
    """Operation lock methods delegate to OperationLock on coordinator."""

    def test_acquire_on_coordinator(self):
        """acquire_operation_lock delegates to OperationLock. (Req 5.3)"""
        with patch.object(_mod, "HeartbeatServer") as mock_hbs:
            mock_hbs.return_value = MagicMock()
            coord = ClusterCoordinator(
                local_ip="10.0.0.1",
                is_master=True,
                membership_file=os.path.join(
                    tempfile.mkdtemp(), "members.json"
                ),
            )
            assert coord.acquire_operation_lock("op-1", "10.0.0.1") is True
            # Second acquire should fail (lock held)
            assert coord.acquire_operation_lock("op-2", "10.0.0.1") is False
            coord.stop()

    def test_release_on_coordinator(self):
        """release_operation_lock delegates to OperationLock. (Req 5.3)"""
        with patch.object(_mod, "HeartbeatServer") as mock_hbs:
            mock_hbs.return_value = MagicMock()
            coord = ClusterCoordinator(
                local_ip="10.0.0.1",
                is_master=True,
                membership_file=os.path.join(
                    tempfile.mkdtemp(), "members.json"
                ),
            )
            coord.acquire_operation_lock("op-1", "10.0.0.1")
            assert coord.release_operation_lock("op-1") is True
            # Can acquire again after release
            assert coord.acquire_operation_lock("op-2", "10.0.0.1") is True
            coord.stop()

    def test_lock_noop_on_follower(self):
        """Lock methods return False on follower. (Req 5.3)"""
        with patch.object(_mod, "HeartbeatClient") as mock_hbc:
            mock_hbc.return_value = MagicMock()
            coord = ClusterCoordinator(
                local_ip="10.0.0.2",
                is_master=False,
                coordinator_ip="10.0.0.1",
            )
            assert coord.acquire_operation_lock("op-1", "10.0.0.2") is False
            assert coord.release_operation_lock("op-1") is False
            coord.stop()


class TestWaitForReady:
    """wait_for_ready() behaviour."""

    def test_coordinator_ready_immediately(self):
        """Coordinator is ready immediately after init."""
        with patch.object(_mod, "HeartbeatServer") as mock_hbs:
            mock_hbs.return_value = MagicMock()
            coord = ClusterCoordinator(
                local_ip="10.0.0.1",
                is_master=True,
                membership_file=os.path.join(
                    tempfile.mkdtemp(), "members.json"
                ),
            )
            assert coord.wait_for_ready(timeout=1) is True
            coord.stop()

    def test_follower_ready_when_coordinator_reachable(self):
        """Follower is ready when HeartbeatClient reports coordinator reachable."""
        with patch.object(_mod, "HeartbeatClient") as mock_hbc:
            mock_client = MagicMock()
            mock_client.is_coordinator_reachable.return_value = True
            mock_hbc.return_value = mock_client
            coord = ClusterCoordinator(
                local_ip="10.0.0.2",
                is_master=False,
                coordinator_ip="10.0.0.1",
            )
            assert coord.wait_for_ready(timeout=1) is True
            coord.stop()

    def test_follower_timeout_when_coordinator_unreachable(self):
        """Follower times out when coordinator is not reachable."""
        with patch.object(_mod, "HeartbeatClient") as mock_hbc:
            mock_client = MagicMock()
            mock_client.is_coordinator_reachable.return_value = False
            mock_hbc.return_value = mock_client
            coord = ClusterCoordinator(
                local_ip="10.0.0.2",
                is_master=False,
                coordinator_ip="10.0.0.1",
            )
            assert coord.wait_for_ready(timeout=1) is False
            coord.stop()


class TestStop:
    """stop() shuts down sub-components."""

    def test_stop_coordinator(self):
        """stop() calls HeartbeatServer.stop()."""
        with patch.object(_mod, "HeartbeatServer") as mock_hbs:
            mock_server = MagicMock()
            mock_hbs.return_value = mock_server
            coord = ClusterCoordinator(
                local_ip="10.0.0.1",
                is_master=True,
                membership_file=os.path.join(
                    tempfile.mkdtemp(), "members.json"
                ),
            )
            coord.stop()
            mock_server.stop.assert_called_once()

    def test_stop_follower(self):
        """stop() calls HeartbeatClient.stop()."""
        with patch.object(_mod, "HeartbeatClient") as mock_hbc:
            mock_client = MagicMock()
            mock_hbc.return_value = mock_client
            coord = ClusterCoordinator(
                local_ip="10.0.0.2",
                is_master=False,
                coordinator_ip="10.0.0.1",
            )
            coord.stop()
            mock_client.stop.assert_called_once()


class TestFollowerLostCallback:
    """on_follower_lost wires to MembershipRegistry.remove_node."""

    def test_follower_lost_removes_from_membership(self):
        """When a follower is lost, it's removed from membership."""
        with patch.object(_mod, "HeartbeatServer") as mock_hbs:
            mock_hbs.return_value = MagicMock()
            coord = ClusterCoordinator(
                local_ip="10.0.0.1",
                is_master=True,
                membership_file=os.path.join(
                    tempfile.mkdtemp(), "members.json"
                ),
            )
            coord.add_vcontroller_node("10.0.0.2")
            assert "10.0.0.2" in coord.get_vcontroller_nodes()

            # Simulate follower lost callback
            coord._on_follower_lost("10.0.0.2")
            assert "10.0.0.2" not in coord.get_vcontroller_nodes()
            coord.stop()
