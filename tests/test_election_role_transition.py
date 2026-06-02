"""
Unit tests for election role transition in ClusterCoordinator.

Tests the behavior of _on_election_won, _on_election_lost,
cancel_election, and _check_existing_coordinator scenarios.

Validates: Requirements 4.1, 4.2, 4.3, 4.6, 5.1, 5.2, 6.4, 10.1, 10.3, 10.4
"""

import importlib.util
import json
import os
import sys
import tempfile
from unittest.mock import MagicMock, patch, call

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


def _make_follower(tmpdir, local_ip="10.0.0.2", coordinator_ip="10.0.0.1", **kwargs):
    """Helper: create a follower-mode ClusterCoordinator with mocked HeartbeatClient."""
    with patch.object(_mod, "HeartbeatClient") as mock_hbc_cls:
        mock_client = MagicMock()
        mock_hbc_cls.return_value = mock_client
        coord = ClusterCoordinator(
            local_ip=local_ip,
            is_master=False,
            coordinator_ip=coordinator_ip,
            membership_file=os.path.join(tmpdir, "members.json"),
            **kwargs,
        )
    return coord, mock_client, mock_hbc_cls


class TestElectionWon:
    """Tests for _on_election_won: follower transitions to coordinator."""

    def test_election_won_stops_heartbeat_client(self):
        """When _on_election_won is called, HeartbeatClient.stop() is called. (Req 4.2)"""
        tmpdir = tempfile.mkdtemp()
        coord, mock_client, _ = _make_follower(tmpdir)

        with patch.object(_mod, "load_config", return_value={}), \
             patch.object(_mod, "save_config", return_value=True), \
             patch.object(_mod, "HeartbeatServer") as mock_hbs_cls, \
             patch.object(_mod, "MembershipRegistry") as mock_mr_cls, \
             patch.object(_mod, "OperationLock"):
            mock_hbs_cls.return_value = MagicMock()
            mock_mr_cls.return_value = MagicMock()

            coord._on_election_won("10.0.0.2")

            mock_client.stop.assert_called_once()

        coord.stop()

    def test_election_won_starts_heartbeat_server(self):
        """When _on_election_won is called, HeartbeatServer is created and started. (Req 4.2)"""
        tmpdir = tempfile.mkdtemp()
        coord, _, _ = _make_follower(tmpdir)

        with patch.object(_mod, "load_config", return_value={}), \
             patch.object(_mod, "save_config", return_value=True), \
             patch.object(_mod, "HeartbeatServer") as mock_hbs_cls, \
             patch.object(_mod, "MembershipRegistry") as mock_mr_cls, \
             patch.object(_mod, "OperationLock"):
            mock_server = MagicMock()
            mock_hbs_cls.return_value = mock_server
            mock_mr_cls.return_value = MagicMock()

            coord._on_election_won("10.0.0.2")

            mock_hbs_cls.assert_called_once()
            mock_server.start.assert_called_once()

        coord.stop()

    def test_election_won_updates_config(self):
        """When _on_election_won is called, config is updated with is_master=True. (Req 4.1)"""
        tmpdir = tempfile.mkdtemp()
        coord, _, _ = _make_follower(tmpdir)

        saved_configs = []

        def capture_save(config):
            saved_configs.append(dict(config))
            return True

        with patch.object(_mod, "load_config", return_value={}), \
             patch.object(_mod, "save_config", side_effect=capture_save), \
             patch.object(_mod, "HeartbeatServer") as mock_hbs_cls, \
             patch.object(_mod, "MembershipRegistry") as mock_mr_cls, \
             patch.object(_mod, "OperationLock"):
            mock_hbs_cls.return_value = MagicMock()
            mock_mr_cls.return_value = MagicMock()

            coord._on_election_won("10.0.0.2")

            assert len(saved_configs) == 1
            assert saved_configs[0]["is_master"] is True
            assert saved_configs[0]["coordinator_ip"] == "10.0.0.2"

        coord.stop()

    def test_election_won_creates_membership_registry(self):
        """When _on_election_won is called, MembershipRegistry is created. (Req 4.3)"""
        tmpdir = tempfile.mkdtemp()
        coord, _, _ = _make_follower(tmpdir)

        with patch.object(_mod, "load_config", return_value={}), \
             patch.object(_mod, "save_config", return_value=True), \
             patch.object(_mod, "HeartbeatServer") as mock_hbs_cls, \
             patch.object(_mod, "MembershipRegistry") as mock_mr_cls, \
             patch.object(_mod, "OperationLock"):
            mock_hbs_cls.return_value = MagicMock()
            mock_registry = MagicMock()
            mock_mr_cls.return_value = mock_registry

            coord._on_election_won("10.0.0.2")

            mock_mr_cls.assert_called_once()
            assert coord._membership_registry is mock_registry

        coord.stop()

    def test_election_won_removes_old_coordinator(self):
        """When _on_election_won is called, old coordinator IP is removed from membership. (Req 4.6)"""
        tmpdir = tempfile.mkdtemp()
        coord, _, _ = _make_follower(
            tmpdir, local_ip="10.0.0.2", coordinator_ip="10.0.0.1"
        )

        with patch.object(_mod, "load_config", return_value={}), \
             patch.object(_mod, "save_config", return_value=True), \
             patch.object(_mod, "HeartbeatServer") as mock_hbs_cls, \
             patch.object(_mod, "MembershipRegistry") as mock_mr_cls, \
             patch.object(_mod, "OperationLock"):
            mock_hbs_cls.return_value = MagicMock()
            mock_registry = MagicMock()
            mock_mr_cls.return_value = mock_registry

            coord._on_election_won("10.0.0.2")

            mock_registry.remove_node.assert_called_once_with("10.0.0.1")

        coord.stop()

    def test_election_won_calls_role_changed_callback(self):
        """When _on_election_won is called, on_role_changed(True) is invoked. (Req 4.1)"""
        tmpdir = tempfile.mkdtemp()
        role_changed_mock = MagicMock()
        coord, _, _ = _make_follower(
            tmpdir, on_role_changed=role_changed_mock
        )

        with patch.object(_mod, "load_config", return_value={}), \
             patch.object(_mod, "save_config", return_value=True), \
             patch.object(_mod, "HeartbeatServer") as mock_hbs_cls, \
             patch.object(_mod, "MembershipRegistry") as mock_mr_cls, \
             patch.object(_mod, "OperationLock"):
            mock_hbs_cls.return_value = MagicMock()
            mock_mr_cls.return_value = MagicMock()

            coord._on_election_won("10.0.0.2")

            role_changed_mock.assert_called_once_with(True)

        coord.stop()


class TestElectionLost:
    """Tests for _on_election_lost: follower reconnects to new coordinator."""

    def test_election_lost_updates_config(self):
        """When _on_election_lost is called, config is updated with new coordinator_ip. (Req 5.1)"""
        tmpdir = tempfile.mkdtemp()
        coord, _, _ = _make_follower(tmpdir)

        saved_configs = []

        def capture_save(config):
            saved_configs.append(dict(config))
            return True

        with patch.object(_mod, "load_config", return_value={}), \
             patch.object(_mod, "save_config", side_effect=capture_save), \
             patch.object(_mod, "HeartbeatClient") as mock_hbc_cls:
            mock_hbc_cls.return_value = MagicMock()

            coord._on_election_lost("10.0.0.5")

            assert len(saved_configs) == 1
            assert saved_configs[0]["coordinator_ip"] == "10.0.0.5"
            assert saved_configs[0]["is_master"] is False

        coord.stop()

    def test_election_lost_restarts_heartbeat_client(self):
        """When _on_election_lost is called, HeartbeatClient is stopped and restarted with winner_ip. (Req 5.2)"""
        tmpdir = tempfile.mkdtemp()
        coord, old_client, _ = _make_follower(
            tmpdir, local_ip="10.0.0.2", coordinator_ip="10.0.0.1"
        )

        with patch.object(_mod, "load_config", return_value={}), \
             patch.object(_mod, "save_config", return_value=True), \
             patch.object(_mod, "HeartbeatClient") as mock_hbc_cls:
            new_client = MagicMock()
            mock_hbc_cls.return_value = new_client

            coord._on_election_lost("10.0.0.5")

            # Old client should be stopped
            old_client.stop.assert_called_once()

            # New HeartbeatClient should be created with winner_ip
            mock_hbc_cls.assert_called_once()
            call_kwargs = mock_hbc_cls.call_args
            assert call_kwargs.kwargs.get("coordinator_ip") == "10.0.0.5" or \
                   (call_kwargs.args and call_kwargs.args[0] == "10.0.0.5") or \
                   call_kwargs[1].get("coordinator_ip") == "10.0.0.5"

            # New client should be started
            new_client.start.assert_called_once()

        coord.stop()


class TestCancelElection:
    """Tests for cancel_election: election is cancelled and state returns to IDLE."""

    def test_cancel_election_resets_state(self):
        """When cancel_election() is called during election, state returns to IDLE. (Req 6.4)"""
        from vcontroller.src.election_manager import ElectionManager, ElectionState

        won_mock = MagicMock()
        lost_mock = MagicMock()

        em = ElectionManager(
            local_ip="10.0.0.2",
            cluster_name="test-cluster",
            election_port=15555,
            election_period=60.0,
            on_election_won=won_mock,
            on_election_lost=lost_mock,
        )

        # Start election
        assert em.start_election() is True
        assert em.state == ElectionState.ELECTING

        # Cancel election
        em.cancel_election()

        # State should return to IDLE
        assert em.state == ElectionState.IDLE

        # Neither callback should have been called
        won_mock.assert_not_called()
        lost_mock.assert_not_called()


class TestExistingCoordinatorCheck:
    """Tests for _check_existing_coordinator: old coordinator return scenarios."""

    def test_existing_coordinator_found_switches_to_follower(self):
        """When active coordinator is found via TCP, node starts as follower. (Req 10.1, 10.3)"""
        tmpdir = tempfile.mkdtemp()
        members_file = os.path.join(tmpdir, "members.json")

        # Write a members.json with another node
        with open(members_file, "w") as f:
            json.dump({"nodes": ["10.0.0.3"]}, f)

        with patch.object(_mod, "HeartbeatServer") as mock_hbs_cls, \
             patch.object(_mod, "HeartbeatClient") as mock_hbc_cls, \
             patch.object(_mod, "load_config", return_value={}), \
             patch.object(_mod, "save_config", return_value=True) as mock_save, \
             patch("socket.socket") as mock_socket_cls:

            mock_hbs_cls.return_value = MagicMock()
            mock_hbc_cls.return_value = MagicMock()

            # TCP connection succeeds — active coordinator found
            mock_sock_instance = MagicMock()
            mock_socket_cls.return_value = mock_sock_instance

            coord = ClusterCoordinator(
                local_ip="10.0.0.1",
                is_master=True,
                membership_file=members_file,
            )

            # Node should have switched to follower mode
            assert coord.is_coordinator() is False
            assert coord._heartbeat_client is not None

            # Config should have been saved with is_master=false
            mock_save.assert_called()
            saved_config = mock_save.call_args[0][0]
            assert saved_config["is_master"] is False
            assert saved_config["coordinator_ip"] == "10.0.0.3"

            coord.stop()

    def test_existing_coordinator_not_found_starts_as_coordinator(self):
        """When no active coordinator is found, node starts as coordinator. (Req 10.4)"""
        tmpdir = tempfile.mkdtemp()
        members_file = os.path.join(tmpdir, "members.json")

        # Write a members.json with another node
        with open(members_file, "w") as f:
            json.dump({"nodes": ["10.0.0.3"]}, f)

        with patch.object(_mod, "HeartbeatServer") as mock_hbs_cls, \
             patch("socket.socket") as mock_socket_cls:

            mock_hbs_cls.return_value = MagicMock()

            # TCP connection fails — no active coordinator
            mock_sock_instance = MagicMock()
            mock_sock_instance.connect.side_effect = OSError("Connection refused")
            mock_socket_cls.return_value = mock_sock_instance

            coord = ClusterCoordinator(
                local_ip="10.0.0.1",
                is_master=True,
                membership_file=members_file,
            )

            # Node should remain as coordinator
            assert coord.is_coordinator() is True
            assert coord._heartbeat_server is not None
            assert coord._membership_registry is not None

            coord.stop()
