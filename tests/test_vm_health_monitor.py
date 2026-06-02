"""
Unit tests for VMHealthMonitor.

Validates: Requirements 1.2, 1.3, 1.5, 2.4, 3.4, 5.3, 5.4, 6.2, 6.3, 6.4, 7.2
"""

import logging
import os
import sys
import threading
import time
from unittest.mock import MagicMock, patch, call

import pytest

# Add vcontroller to sys.path so internal imports resolve
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))

# Ensure clean import of the module
for _k in list(sys.modules.keys()):
    if _k.startswith("src.") or _k == "src":
        sys.modules.pop(_k, None)

import src.vm_health_monitor as _vm_health_monitor_mod
from src.vm_health_monitor import VMHealthMonitor, DEFAULT_HEALTH_CHECK_INTERVAL


def _make_monitor(**overrides):
    """Create a VMHealthMonitor with all dependencies mocked."""
    kwargs = {
        "rebalancer": MagicMock(),
        "vm_lifecycle": MagicMock(),
        "provisioner": MagicMock(),
        "cluster_coordinator": MagicMock(),
        "local_ip": "10.0.0.1",
    }
    kwargs.update(overrides)
    return VMHealthMonitor(**kwargs)


# ---------------------------------------------------------------------------
# Requirement 1.2 — Default interval is 60 seconds
# ---------------------------------------------------------------------------
class TestDefaultInterval:
    """Validates: Requirement 1.2"""

    def test_default_interval_is_60(self):
        monitor = _make_monitor()
        assert monitor._interval == 60.0

    def test_default_constant_value(self):
        assert DEFAULT_HEALTH_CHECK_INTERVAL == 60.0


# ---------------------------------------------------------------------------
# Requirement 1.3 — Env var override for interval
# ---------------------------------------------------------------------------
class TestEnvVarInterval:
    """Validates: Requirement 1.3"""

    def test_env_var_overrides_default(self):
        with patch.dict(os.environ, {"VM_HEALTH_CHECK_INTERVAL": "120"}):
            monitor = _make_monitor()
        assert monitor._interval == 120.0

    def test_env_var_float_value(self):
        with patch.dict(os.environ, {"VM_HEALTH_CHECK_INTERVAL": "30.5"}):
            monitor = _make_monitor()
        assert monitor._interval == 30.5

    def test_invalid_env_var_falls_back_to_default(self):
        with patch.dict(os.environ, {"VM_HEALTH_CHECK_INTERVAL": "not_a_number"}):
            monitor = _make_monitor()
        assert monitor._interval == 60.0


# ---------------------------------------------------------------------------
# Requirement 1.5 — Health check logs cycle start
# ---------------------------------------------------------------------------
class TestHealthCheckLogging:
    """Validates: Requirement 1.5"""

    def test_health_check_logs_cycle_start(self, caplog):
        monitor = _make_monitor()
        monitor._running = True
        monitor._cluster_coordinator.get_vcontroller_nodes.return_value = ["10.0.0.1"]
        monitor._rebalancer.get_vm_distribution.return_value = {
            "10.0.0.1": ["cloudstack-management-1"]
        }
        monitor._rebalancer.calculate_optimal_placement.return_value = {
            "10.0.0.1": ["cloudstack-management-1"]
        }

        with patch.object(_vm_health_monitor_mod, "load_config", return_value={"key": "val"}):
            with caplog.at_level(logging.INFO):
                monitor._run_health_check()

        assert any("starting health check cycle" in r.message.lower() for r in caplog.records)


# ---------------------------------------------------------------------------
# Requirement 2.4 — No recovery when distribution matches plan
# ---------------------------------------------------------------------------
class TestNoRecoveryWhenHealthy:
    """Validates: Requirement 2.4"""

    def test_no_recovery_when_all_vms_present(self, caplog):
        monitor = _make_monitor()
        monitor._running = True
        monitor._cluster_coordinator.get_vcontroller_nodes.return_value = ["10.0.0.1"]
        monitor._rebalancer.get_vm_distribution.return_value = {
            "10.0.0.1": ["cloudstack-management-1", "cloudstack-haproxy-1"]
        }
        monitor._rebalancer.calculate_optimal_placement.return_value = {
            "10.0.0.1": ["cloudstack-management-1", "cloudstack-haproxy-1"]
        }

        with patch.object(_vm_health_monitor_mod, "load_config", return_value={"key": "val"}):
            with caplog.at_level(logging.INFO):
                monitor._run_health_check()

        # Operation lock should never be acquired when nothing is missing
        monitor._cluster_coordinator.acquire_operation_lock.assert_not_called()
        assert any("all vms healthy" in r.message.lower() for r in caplog.records)


# ---------------------------------------------------------------------------
# Requirement 3.4 — Provisioning failure doesn't stop remaining recoveries
# ---------------------------------------------------------------------------
class TestProvisioningFailureContinues:
    """Validates: Requirement 3.4"""

    def test_failure_on_first_vm_still_recovers_second(self):
        monitor = _make_monitor()
        monitor._running = True  # simulate active monitor
        monitor._cluster_coordinator.get_vcontroller_nodes.return_value = [
            "10.0.0.1"
        ]
        monitor._rebalancer.get_vm_distribution.return_value = {
            "10.0.0.1": [],
        }
        monitor._rebalancer.calculate_optimal_placement.return_value = {
            "10.0.0.1": ["cloudstack-management-1", "cloudstack-haproxy-1"],
        }
        monitor._cluster_coordinator.acquire_operation_lock.return_value = True

        # First provisioning fails, second succeeds
        monitor._vm_lifecycle.provision_management_server.return_value = False
        monitor._vm_lifecycle.provision_haproxy_server.return_value = True
        monitor._rebalancer.migrate_vm.return_value = True

        with patch.object(_vm_health_monitor_mod, "load_config", return_value={"key": "val"}):
            monitor._run_health_check()

        # Both provisioning methods should have been called
        monitor._vm_lifecycle.provision_management_server.assert_called_once()
        monitor._vm_lifecycle.provision_haproxy_server.assert_called_once()


# ---------------------------------------------------------------------------
# Requirement 5.3 — Lock acquisition failure skips recovery cycle
# ---------------------------------------------------------------------------
class TestLockAcquisitionFailure:
    """Validates: Requirement 5.3"""

    def test_lock_failure_skips_recovery(self, caplog):
        monitor = _make_monitor()
        monitor._running = True
        monitor._cluster_coordinator.get_vcontroller_nodes.return_value = ["10.0.0.1"]
        monitor._rebalancer.get_vm_distribution.return_value = {"10.0.0.1": []}
        monitor._rebalancer.calculate_optimal_placement.return_value = {
            "10.0.0.1": ["cloudstack-management-1"]
        }
        monitor._cluster_coordinator.acquire_operation_lock.return_value = False

        with patch.object(_vm_health_monitor_mod, "load_config", return_value={"key": "val"}):
            with caplog.at_level(logging.WARNING):
                monitor._run_health_check()

        # No provisioning should happen
        monitor._vm_lifecycle.provision_management_server.assert_not_called()
        assert any("deferring recovery" in r.message.lower() for r in caplog.records)


# ---------------------------------------------------------------------------
# Requirement 5.4 — Overlapping health check is skipped
# ---------------------------------------------------------------------------
class TestOverlappingHealthCheck:
    """Validates: Requirement 5.4"""

    def test_overlapping_check_is_skipped(self, caplog):
        monitor = _make_monitor()

        # Simulate the check lock being held by another thread
        monitor._check_lock.acquire()
        try:
            with caplog.at_level(logging.INFO):
                monitor._run_health_check()

            # Should log that a check is already running
            assert any("already running" in r.message.lower() for r in caplog.records)
            # No cluster operations should have been attempted
            monitor._cluster_coordinator.get_vcontroller_nodes.assert_not_called()
        finally:
            monitor._check_lock.release()


# ---------------------------------------------------------------------------
# Requirement 6.4 — start() and stop() lifecycle
# ---------------------------------------------------------------------------
class TestStartStopLifecycle:
    """Validates: Requirement 6.4"""

    def test_start_creates_running_thread(self):
        monitor = _make_monitor(health_check_interval=0.1)
        monitor.start()
        try:
            assert monitor._running is True
            assert monitor._thread is not None
            assert monitor._thread.is_alive()
            assert monitor._thread.daemon is True
        finally:
            monitor.stop()

    def test_stop_sets_running_false(self):
        monitor = _make_monitor(health_check_interval=0.1)
        monitor.start()
        monitor.stop()
        assert monitor._running is False

    def test_double_start_does_not_create_second_thread(self):
        monitor = _make_monitor(health_check_interval=0.1)
        monitor.start()
        first_thread = monitor._thread
        monitor.start()  # second call should be a no-op
        assert monitor._thread is first_thread
        monitor.stop()


# ---------------------------------------------------------------------------
# Requirement 6.2 — stop() completes within 10 seconds
# ---------------------------------------------------------------------------
class TestStopTimeout:
    """Validates: Requirement 6.2"""

    def test_stop_completes_within_10_seconds(self):
        monitor = _make_monitor(health_check_interval=0.1)
        monitor.start()
        start_time = time.time()
        monitor.stop()
        elapsed = time.time() - start_time
        assert elapsed < 10.0


# ---------------------------------------------------------------------------
# Requirement 6.3 — Lock released on stop
# ---------------------------------------------------------------------------
class TestLockReleasedOnStop:
    """Validates: Requirement 6.3"""

    def test_operation_lock_released_on_stop(self):
        monitor = _make_monitor(health_check_interval=0.1)
        # Simulate that the monitor holds an operation lock
        monitor._has_operation_lock = True
        monitor.stop()

        monitor._cluster_coordinator.release_operation_lock.assert_called_once_with(
            "vm_health_recovery"
        )
        assert monitor._has_operation_lock is False

    def test_no_release_when_lock_not_held(self):
        monitor = _make_monitor(health_check_interval=0.1)
        monitor._has_operation_lock = False
        monitor.stop()

        monitor._cluster_coordinator.release_operation_lock.assert_not_called()


# ---------------------------------------------------------------------------
# Requirement 7.2 — wait_for_vm_ready() called before MySQL migration
# ---------------------------------------------------------------------------
class TestMySQLReadinessWait:
    """Validates: Requirement 7.2"""

    def test_wait_for_vm_ready_called_before_migration(self):
        monitor = _make_monitor()
        config = {"ha_mysql_ips": ["10.0.1.1", "10.0.1.2", "10.0.1.3"]}
        missing = {
            "vm_name": "cloudstack-mysql-2",
            "vm_type": "mysql",
            "index": 2,
            "target_node": "10.0.0.2",
        }

        monitor._vm_lifecycle.provision_mysql_server_ha.return_value = True
        monitor._provisioner.wait_for_vm_ready.return_value = True
        monitor._rebalancer.migrate_vm.return_value = True

        result = monitor._recover_vm(missing, config)

        assert result is True
        # wait_for_vm_ready should be called with the correct MySQL IP
        monitor._provisioner.wait_for_vm_ready.assert_called_once_with("10.0.1.2")
        # Migration should happen after readiness
        monitor._rebalancer.migrate_vm.assert_called_once_with(
            "cloudstack-mysql-2", "10.0.0.1", "10.0.0.2"
        )

    def test_migration_skipped_when_vm_not_ready(self):
        monitor = _make_monitor()
        config = {"ha_mysql_ips": ["10.0.1.1", "10.0.1.2", "10.0.1.3"]}
        missing = {
            "vm_name": "cloudstack-mysql-1",
            "vm_type": "mysql",
            "index": 1,
            "target_node": "10.0.0.2",
        }

        monitor._vm_lifecycle.provision_mysql_server_ha.return_value = True
        monitor._provisioner.wait_for_vm_ready.return_value = False

        result = monitor._recover_vm(missing, config)

        assert result is False
        monitor._rebalancer.migrate_vm.assert_not_called()
