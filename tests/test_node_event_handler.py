"""
Unit tests for NodeEventHandler.

Validates that on_node_added and on_node_removed correctly delegate
to CephManager, VMRebalancer, and ClusterCoordinator.
"""

import importlib
import sys
import os
from unittest.mock import MagicMock, call, patch

import pytest

# Stub out libvirt (system dependency) before importing modules
for _mod in ("libvirt", "watchdog", "watchdog.observers", "watchdog.events", "psutil"):
    if _mod not in sys.modules:
        sys.modules[_mod] = MagicMock()

# Force vcontroller/src as the 'src' package by clearing any cached
# tui/src entries and putting vcontroller/ at the front of sys.path.
_vc_dir = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "vcontroller"))
for _k in list(sys.modules.keys()):
    if _k.startswith("src.") or _k == "src":
        sys.modules.pop(_k, None)
if _vc_dir in sys.path:
    sys.path.remove(_vc_dir)
sys.path.insert(0, _vc_dir)

# Now import — this will load vcontroller/src, not tui/src
import src.node_event_handler as _neh_mod
NodeEventHandler = _neh_mod.NodeEventHandler


# Patch distribute_credentials_to_node globally for all tests
@pytest.fixture(autouse=True)
def mock_distribute_credentials():
    with patch.object(_neh_mod, 'distribute_credentials_to_node', return_value=True):
        yield


@pytest.fixture
def ceph_manager():
    return MagicMock()


@pytest.fixture
def rebalancer():
    return MagicMock()


@pytest.fixture
def coordinator():
    mock = MagicMock()
    mock.is_coordinator.return_value = True
    mock.acquire_operation_lock.return_value = True
    return mock


@pytest.fixture
def handler(ceph_manager, rebalancer, coordinator):
    return NodeEventHandler(ceph_manager, rebalancer, coordinator)


@pytest.fixture
def node_info():
    return {
        'ip': '192.168.1.50',
        'hostname': 'node-50',
        'resources': {'cpu_count': 8, 'memory_total': 16 * 1024**3},
    }


LOCAL_IP = '192.168.1.10'


class TestOnNodeAdded:
    def test_adds_node_to_membership(self, handler, coordinator, ceph_manager, node_info):
        ceph_manager.is_ceph_available.return_value = False
        handler.on_node_added(node_info, LOCAL_IP)
        coordinator.add_vcontroller_node.assert_called_once_with('192.168.1.50')

    def test_follower_skips_cluster_operations(self, handler, coordinator, ceph_manager, rebalancer, node_info):
        coordinator.is_coordinator.return_value = False
        handler.on_node_added(node_info, LOCAL_IP)
        # Membership update still happens
        coordinator.add_vcontroller_node.assert_called_once()
        # But no Ceph or rebalance work
        ceph_manager.is_ceph_available.assert_not_called()
        rebalancer.rebalance_on_node_add.assert_not_called()

    def test_coordinator_checks_ceph_and_rebalances(self, handler, ceph_manager, rebalancer, coordinator, node_info):
        ceph_manager.is_ceph_available.return_value = True
        ceph_manager.get_cluster_size.return_value = 3
        ceph_manager.get_cluster_health.return_value = 'HEALTH_OK'
        coordinator.get_vcontroller_nodes.return_value = {'192.168.1.10', '192.168.1.50'}

        handler.on_node_added(node_info, LOCAL_IP)

        ceph_manager.is_ceph_available.assert_called_once()
        ceph_manager._increase_replication.assert_called_once()
        rebalancer.rebalance_on_node_add.assert_called_once()
        call_args = rebalancer.rebalance_on_node_add.call_args
        assert call_args[0][0] == node_info
        assert len(call_args[1]['all_nodes']) == 2

    def test_skips_replication_increase_when_cluster_small(self, handler, ceph_manager, node_info):
        ceph_manager.is_ceph_available.return_value = True
        ceph_manager.get_cluster_size.return_value = 2

        handler.on_node_added(node_info, LOCAL_IP)

        ceph_manager._increase_replication.assert_not_called()

    def test_skips_ceph_when_not_available(self, handler, ceph_manager, rebalancer, coordinator, node_info):
        ceph_manager.is_ceph_available.return_value = False
        coordinator.get_vcontroller_nodes.return_value = {'192.168.1.10', '192.168.1.50'}

        handler.on_node_added(node_info, LOCAL_IP)

        ceph_manager.get_cluster_size.assert_not_called()
        # Rebalancing still happens
        rebalancer.rebalance_on_node_add.assert_called_once()

    def test_skips_when_lock_not_acquired(self, handler, coordinator, ceph_manager, rebalancer, node_info):
        coordinator.acquire_operation_lock.return_value = False

        handler.on_node_added(node_info, LOCAL_IP)

        ceph_manager.is_ceph_available.assert_not_called()
        rebalancer.rebalance_on_node_add.assert_not_called()

    def test_releases_lock_on_success(self, handler, coordinator, ceph_manager, node_info):
        ceph_manager.is_ceph_available.return_value = False

        handler.on_node_added(node_info, LOCAL_IP)

        coordinator.release_operation_lock.assert_called_once_with('add_node_192.168.1.50')

    def test_releases_lock_on_exception(self, handler, coordinator, ceph_manager, node_info):
        ceph_manager.is_ceph_available.side_effect = RuntimeError("boom")

        with pytest.raises(RuntimeError):
            handler.on_node_added(node_info, LOCAL_IP)

        coordinator.release_operation_lock.assert_called_once_with('add_node_192.168.1.50')


class TestOnNodeRemoved:
    def test_removes_node_from_membership(self, handler, coordinator, node_info):
        coordinator.is_coordinator.return_value = False
        handler.on_node_removed(node_info, LOCAL_IP)
        coordinator.remove_vcontroller_node.assert_called_once_with('192.168.1.50')

    def test_follower_skips_cluster_operations(self, handler, coordinator, ceph_manager, rebalancer, node_info):
        coordinator.is_coordinator.return_value = False
        handler.on_node_removed(node_info, LOCAL_IP)
        ceph_manager.is_ceph_available.assert_not_called()
        rebalancer.handle_node_failure.assert_not_called()

    def test_coordinator_removes_from_ceph_and_triggers_failover(self, handler, ceph_manager, rebalancer, coordinator, node_info):
        ceph_manager.is_ceph_available.return_value = True
        ceph_manager.is_node_in_cluster.return_value = True
        ceph_manager.remove_node_from_cluster.return_value = True
        ceph_manager.get_cluster_size.return_value = 2
        ceph_manager.get_cluster_health.return_value = 'HEALTH_WARN'
        coordinator.get_vcontroller_nodes.return_value = {'192.168.1.10'}

        handler.on_node_removed(node_info, LOCAL_IP)

        ceph_manager.remove_node_from_cluster.assert_called_once_with('192.168.1.50')
        rebalancer.handle_node_failure.assert_called_once()

    def test_skips_ceph_removal_when_node_not_in_cluster(self, handler, ceph_manager, node_info):
        ceph_manager.is_ceph_available.return_value = True
        ceph_manager.is_node_in_cluster.return_value = False

        handler.on_node_removed(node_info, LOCAL_IP)

        ceph_manager.remove_node_from_cluster.assert_not_called()

    def test_logs_warning_on_ceph_removal_failure(self, handler, ceph_manager, coordinator, node_info):
        ceph_manager.is_ceph_available.return_value = True
        ceph_manager.is_node_in_cluster.return_value = True
        ceph_manager.remove_node_from_cluster.return_value = False
        coordinator.get_vcontroller_nodes.return_value = {'192.168.1.10'}

        handler.on_node_removed(node_info, LOCAL_IP)

        # Should still trigger failover even if Ceph removal failed
        handler.rebalancer.handle_node_failure.assert_called_once()

    def test_skips_when_lock_not_acquired(self, handler, coordinator, ceph_manager, rebalancer, node_info):
        coordinator.acquire_operation_lock.return_value = False

        handler.on_node_removed(node_info, LOCAL_IP)

        ceph_manager.is_ceph_available.assert_not_called()
        rebalancer.handle_node_failure.assert_not_called()

    def test_releases_lock_on_success(self, handler, coordinator, ceph_manager, node_info):
        ceph_manager.is_ceph_available.return_value = False

        handler.on_node_removed(node_info, LOCAL_IP)

        coordinator.release_operation_lock.assert_called_once_with('remove_node_192.168.1.50')

    def test_releases_lock_on_exception(self, handler, coordinator, ceph_manager, node_info):
        ceph_manager.is_ceph_available.side_effect = RuntimeError("boom")

        with pytest.raises(RuntimeError):
            handler.on_node_removed(node_info, LOCAL_IP)

        coordinator.release_operation_lock.assert_called_once_with('remove_node_192.168.1.50')
