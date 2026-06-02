"""
Unit tests for CoordinatorAnnouncer lifecycle.

Validates: Requirements 1.4, 1.5, 1.6
"""

import logging
import os
import socket
import sys
import threading
import time
from unittest.mock import MagicMock, patch

import pytest

# Add vcontroller to sys.path and clear cached src modules to avoid
# namespace collision with tui/src when running the full test suite.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))
for _k in list(sys.modules.keys()):
    if _k.startswith("src.") or _k == "src":
        sys.modules.pop(_k, None)

from src.coordinator_announcer import CoordinatorAnnouncer
import src.coordinator_announcer as _announcer_mod


def _make_mock_socket():
    """Create a MagicMock socket that behaves enough for the announcer."""
    mock_sock = MagicMock()
    mock_sock.sendto.return_value = 0
    return mock_sock


class TestCoordinatorAnnouncerStartStop:
    """Start/stop lifecycle tests. Validates: Requirements 1.4, 1.5"""

    def test_start_creates_daemon_thread(self):
        """start() should create a daemon thread named 'coordinator-announcer'."""
        with patch.object(_announcer_mod.socket, "socket", return_value=_make_mock_socket()):
            announcer = CoordinatorAnnouncer(
                coordinator_ip="10.0.0.1",
                cluster_name="test-cluster",
                port=18200,
                interval=0.3,
            )
            announcer.start()
            try:
                time.sleep(0.3)
                assert announcer._thread is not None
                assert announcer._thread.is_alive()
                assert announcer._thread.daemon is True
                assert announcer._thread.name == "coordinator-announcer"
            finally:
                announcer.stop()

    def test_start_creates_socket_with_so_broadcast(self):
        """start() should create a UDP socket with SO_BROADCAST enabled."""
        mock_sock = _make_mock_socket()
        with patch.object(_announcer_mod.socket, "socket", return_value=mock_sock):
            announcer = CoordinatorAnnouncer(
                coordinator_ip="10.0.0.1",
                cluster_name="test-cluster",
                port=18200,
                interval=0.3,
            )
            announcer.start()
            try:
                time.sleep(0.3)
                assert announcer._socket is not None
                # Verify SO_BROADCAST was set via setsockopt
                calls = mock_sock.setsockopt.call_args_list
                broadcast_set = any(
                    args[0] == socket.SOL_SOCKET and args[1] == socket.SO_BROADCAST
                    for args, _ in [c for c in calls]
                )
                assert broadcast_set
            finally:
                announcer.stop()

    def test_stop_stops_thread_and_closes_socket(self):
        """stop() should stop the thread and close the socket."""
        with patch.object(_announcer_mod.socket, "socket", return_value=_make_mock_socket()):
            announcer = CoordinatorAnnouncer(
                coordinator_ip="10.0.0.1",
                cluster_name="test-cluster",
                port=18200,
                interval=0.3,
            )
            announcer.start()
            time.sleep(0.3)

            thread = announcer._thread
            assert thread.is_alive()

            announcer.stop()

            assert not thread.is_alive()
            assert announcer._running is False

    def test_stop_without_start(self):
        """Calling stop on an announcer that was never started should not raise."""
        announcer = CoordinatorAnnouncer(
            coordinator_ip="10.0.0.1",
            cluster_name="test-cluster",
            port=18200,
            interval=1.0,
        )
        announcer.stop()  # Should not raise


class TestCoordinatorAnnouncerSendErrorHandling:
    """Error handling on send failure. Validates: Requirement 1.6"""

    def test_send_failure_logs_warning_and_continues(self):
        """When sendto raises OSError, the announcer logs and keeps running."""
        send_count = {"calls": 0}
        mock_sock = _make_mock_socket()

        def flaky_sendto(data, addr):
            send_count["calls"] += 1
            if send_count["calls"] == 1:
                raise OSError("Simulated send failure")
            return len(data)

        mock_sock.sendto.side_effect = flaky_sendto

        with patch.object(_announcer_mod.socket, "socket", return_value=mock_sock):
            announcer = CoordinatorAnnouncer(
                coordinator_ip="10.0.0.1",
                cluster_name="test-cluster",
                port=18201,
                interval=0.2,
            )
            announcer.start()
            try:
                deadline = time.time() + 5.0
                while send_count["calls"] < 2 and time.time() < deadline:
                    time.sleep(0.1)

                assert announcer._running is True
                assert announcer._thread.is_alive()
                assert send_count["calls"] >= 2
            finally:
                announcer.stop()

    def test_send_failure_is_logged(self, caplog):
        """When sendto raises OSError, a warning should be logged."""
        mock_sock = _make_mock_socket()
        mock_sock.sendto.side_effect = OSError("Network unreachable")

        with patch.object(_announcer_mod.socket, "socket", return_value=mock_sock):
            with caplog.at_level(logging.WARNING):
                announcer = CoordinatorAnnouncer(
                    coordinator_ip="10.0.0.1",
                    cluster_name="test-cluster",
                    port=18202,
                    interval=0.2,
                )
                announcer.start()
                try:
                    time.sleep(0.5)
                    assert any(
                        "send failed" in record.message
                        for record in caplog.records
                    )
                finally:
                    announcer.stop()


from src.coordinator_discovery import CoordinatorDiscovery
from src.coordinator_announcer import (
    AnnouncementPayload,
    serialize_announcement,
)


class TestCoordinatorDiscoveryTimeout:
    """Timeout detection tests. Validates: Requirement 2.6"""

    def test_timeout_fires_on_coordinator_lost(self):
        """When no broadcast is received for timeout seconds, on_coordinator_lost fires."""
        lost_called = threading.Event()

        discovery = CoordinatorDiscovery(
            cluster_name="test-cluster",
            port=19200,
            timeout=2.0,
            on_coordinator_lost=lambda: lost_called.set(),
        )

        # Simulate receiving a valid payload to set initial state
        payload = AnnouncementPayload(
            coordinator_ip="10.0.0.1",
            cluster_name="test-cluster",
            timestamp=time.time(),
        )
        discovery._process_payload(serialize_announcement(payload))

        # Manipulate _last_seen to simulate timeout
        with discovery._lock:
            discovery._last_seen = time.time() - 10.0

        # Start only the timeout thread (not the listen thread to avoid port binding)
        discovery._running = True
        discovery._timeout_thread = threading.Thread(
            target=discovery._timeout_loop,
            daemon=True,
        )
        discovery._timeout_thread.start()

        try:
            assert lost_called.wait(timeout=5.0), (
                "on_coordinator_lost was not called within expected time"
            )
        finally:
            discovery._running = False
            discovery._timeout_thread.join(timeout=3.0)

    def test_timeout_does_not_fire_when_broadcasts_recent(self):
        """on_coordinator_lost should NOT fire when last_seen is recent."""
        lost_called = threading.Event()

        discovery = CoordinatorDiscovery(
            cluster_name="test-cluster",
            port=19201,
            timeout=30.0,
            on_coordinator_lost=lambda: lost_called.set(),
        )

        # Simulate receiving a valid payload (last_seen = now)
        payload = AnnouncementPayload(
            coordinator_ip="10.0.0.1",
            cluster_name="test-cluster",
            timestamp=time.time(),
        )
        discovery._process_payload(serialize_announcement(payload))

        # Start only the timeout thread
        discovery._running = True
        discovery._timeout_thread = threading.Thread(
            target=discovery._timeout_loop,
            daemon=True,
        )
        discovery._timeout_thread.start()

        try:
            # Wait a bit — callback should NOT fire
            assert not lost_called.wait(timeout=1.5), (
                "on_coordinator_lost should not fire when broadcasts are recent"
            )
        finally:
            discovery._running = False
            discovery._timeout_thread.join(timeout=3.0)

    def test_timeout_fires_only_once_until_reset(self):
        """on_coordinator_lost should fire once, not repeatedly, until a new broadcast resets it."""
        call_count = {"n": 0}
        lock = threading.Lock()

        def on_lost():
            with lock:
                call_count["n"] += 1

        discovery = CoordinatorDiscovery(
            cluster_name="test-cluster",
            port=19202,
            timeout=1.0,
            on_coordinator_lost=on_lost,
        )

        # Set initial state and immediately expire it
        payload = AnnouncementPayload(
            coordinator_ip="10.0.0.1",
            cluster_name="test-cluster",
            timestamp=time.time(),
        )
        discovery._process_payload(serialize_announcement(payload))
        with discovery._lock:
            discovery._last_seen = time.time() - 10.0

        # Run timeout loop briefly
        discovery._running = True
        discovery._timeout_thread = threading.Thread(
            target=discovery._timeout_loop,
            daemon=True,
        )
        discovery._timeout_thread.start()

        try:
            time.sleep(2.0)
            with lock:
                assert call_count["n"] == 1, (
                    f"on_coordinator_lost should fire exactly once, got {call_count['n']}"
                )
        finally:
            discovery._running = False
            discovery._timeout_thread.join(timeout=3.0)


class TestCoordinatorDiscoveryStopCleanup:
    """Stop/cleanup lifecycle tests. Validates: Requirement 2.7"""

    def test_stop_terminates_threads(self):
        """stop() should terminate both listener and timeout threads."""
        discovery = CoordinatorDiscovery(
            cluster_name="test-cluster",
            port=19203,
            timeout=30.0,
        )

        # Use a mock socket instead of binding to a real port
        discovery._running = True
        discovery._socket = MagicMock()

        discovery._listen_thread = threading.Thread(
            target=discovery._listen_loop,
            daemon=True,
        )
        discovery._timeout_thread = threading.Thread(
            target=discovery._timeout_loop,
            daemon=True,
        )
        # Only start the timeout thread to avoid socket recv calls
        discovery._timeout_thread.start()

        try:
            assert discovery._timeout_thread.is_alive()
        finally:
            discovery.stop()

        assert not discovery._timeout_thread.is_alive()
        assert discovery._running is False

    def test_stop_closes_socket(self):
        """stop() should close the UDP socket."""
        discovery = CoordinatorDiscovery(
            cluster_name="test-cluster",
            port=19204,
            timeout=30.0,
        )

        # Use a mock socket to avoid real network I/O
        mock_sock = MagicMock()
        discovery._socket = mock_sock
        discovery._running = False

        discovery.stop()

        mock_sock.close.assert_called()

    def test_stop_without_start_does_not_raise(self):
        """Calling stop() on a discovery that was never started should not raise."""
        discovery = CoordinatorDiscovery(
            cluster_name="test-cluster",
            port=19205,
            timeout=30.0,
        )
        discovery.stop()  # Should not raise

    def test_stop_sets_running_false(self):
        """stop() should set _running to False."""
        discovery = CoordinatorDiscovery(
            cluster_name="test-cluster",
            port=19206,
            timeout=30.0,
        )
        discovery._running = True
        discovery.stop()
        assert discovery._running is False


# ---------------------------------------------------------------------------
# VController wiring tests
# Validates: Requirements 4.1, 4.2, 4.4
# ---------------------------------------------------------------------------


def _make_coordinator_config():
    """Return a minimal config dict for a coordinator (master) node."""
    return {
        "host_ip": "10.0.0.1/24",
        "cluster_name": "test-cluster",
        "mgmt_server": "",
    }


def _make_follower_config():
    """Return a minimal config dict for a follower node."""
    return {
        "host_ip": "10.0.0.2/24",
        "cluster_name": "test-cluster",
        "mgmt_server": "10.0.0.1",
    }


def _import_vcontroller_with_mocks():
    """Import VController with all heavy dependencies mocked out.

    Returns (VController_class, mocks_dict, all_patches, saved) where
    mocks_dict contains references to the mock objects injected into
    the main module.

    This avoids triggering imports of unavailable system libraries
    (libvirt, watchdog, yaml, jinja2, etc.) by pre-populating
    sys.modules with mocks before importing main.
    """
    # Third-party modules that may not be installed in the test env
    stub_modules = [
        "libvirt",
        "watchdog",
        "watchdog.observers",
        "watchdog.events",
        "yaml",
        "jinja2",
        "requests",
        "flask",
    ]
    saved = {}
    for mod_name in stub_modules:
        saved[mod_name] = sys.modules.get(mod_name)
        sys.modules[mod_name] = MagicMock()

    # Remove cached 'main' and all src.* so we get a fresh import
    for key in list(sys.modules.keys()):
        if key == "main" or key.startswith("main.") or key.startswith("src.") or key == "src":
            sys.modules.pop(key, None)

    # Ensure vcontroller/ is at the front of sys.path so 'import src'
    # resolves to vcontroller/src (not tui/src).
    _vc_dir = os.path.join(os.path.dirname(__file__), "..", "vcontroller")
    _vc_dir = os.path.normpath(_vc_dir)
    if _vc_dir in sys.path:
        sys.path.remove(_vc_dir)
    sys.path.insert(0, _vc_dir)

    # Patch config functions first (needed at import time by _get_local_ip)
    config_patches = {
        "src.config.load_config": patch("src.config.load_config"),
        "src.config.get_is_master": patch("src.config.get_is_master"),
        "src.config.setup_logging": patch("src.config.setup_logging"),
        "src.config.save_config": patch("src.config.save_config"),
        "src.config.load_state": patch("src.config.load_state"),
        "src.config.save_state": patch("src.config.save_state"),
    }

    active = {}
    for key, p in config_patches.items():
        active[key] = p.start()

    # Import main — this pulls in all src.* submodules
    import main as main_mod

    # Patch the heavy classes on the already-imported main module
    class_patches = {
        "VMProvisioner": patch.object(main_mod, "VMProvisioner"),
        "AnsibleManager": patch.object(main_mod, "AnsibleManager"),
        "NodeDiscovery": patch.object(main_mod, "NodeDiscovery"),
        "VMRebalancer": patch.object(main_mod, "VMRebalancer"),
        "CephManager": patch.object(main_mod, "CephManager"),
        "ClusterCoordinator": patch.object(main_mod, "ClusterCoordinator"),
        "HAConfigPoller": patch.object(main_mod, "HAConfigPoller"),
        "NetworkSetup": patch.object(main_mod, "NetworkSetup"),
        "VMLifecycle": patch.object(main_mod, "VMLifecycle"),
        "VMPlacementRegistry": patch.object(main_mod, "VMPlacementRegistry"),
        "CephJoiner": patch.object(main_mod, "CephJoiner"),
        "NodeEventHandler": patch.object(main_mod, "NodeEventHandler"),
        "ClusterAPI": patch.object(main_mod, "ClusterAPI"),
        "start_watcher": patch.object(main_mod, "start_watcher", return_value=None),
    }
    for key, p in class_patches.items():
        active[key] = p.start()

    all_patches = {**config_patches, **class_patches}

    return main_mod.VController, active, all_patches, saved


def _cleanup_vcontroller_mocks(all_patches, saved):
    """Stop all patches and restore stubbed sys.modules entries."""
    for p in all_patches.values():
        try:
            p.stop()
        except RuntimeError:
            pass
    for mod_name, original in saved.items():
        if original is None:
            sys.modules.pop(mod_name, None)
        else:
            sys.modules[mod_name] = original
    sys.modules.pop("main", None)


class TestVControllerCoordinatorWiring:
    """VController no longer starts CoordinatorAnnouncer — UDP discovery removed.

    These tests verify that the coordinator announcer/discovery are NOT
    instantiated after the removal of UDP broadcast systems.
    Validates: Requirement 4.1 (superseded by TCP heartbeat)
    """

    def test_coordinator_does_not_start_announcer(self):
        """On a coordinator node, _init_cluster_coordinator does NOT create a CoordinatorAnnouncer."""
        VController, mocks, all_patches, saved = _import_vcontroller_with_mocks()
        try:
            config = _make_coordinator_config()
            mocks["src.config.load_config"].return_value = config
            mocks["src.config.get_is_master"].return_value = True
            mocks["ClusterCoordinator"].return_value.wait_for_ready.return_value = True

            vc = VController()
            vc.local_ip = "10.0.0.1"
            vc._init_cluster_coordinator()

            # CoordinatorAnnouncer and CoordinatorDiscovery are no longer
            # imported or instantiated in main.py — verify they don't exist
            assert not hasattr(vc, 'coordinator_announcer')
            assert not hasattr(vc, 'coordinator_discovery')
        finally:
            _cleanup_vcontroller_mocks(all_patches, saved)


class TestVControllerFollowerWiring:
    """VController no longer starts CoordinatorDiscovery — UDP discovery removed.

    Validates: Requirement 4.2 (superseded by TCP heartbeat)
    """

    def test_follower_does_not_start_discovery(self):
        """On a follower node, _init_cluster_coordinator does NOT create a CoordinatorDiscovery."""
        VController, mocks, all_patches, saved = _import_vcontroller_with_mocks()
        try:
            config = _make_follower_config()
            mocks["src.config.load_config"].return_value = config
            mocks["src.config.get_is_master"].return_value = False
            mocks["ClusterCoordinator"].return_value.wait_for_ready.return_value = True

            vc = VController()
            vc.local_ip = "10.0.0.2"
            vc._init_cluster_coordinator()

            # CoordinatorDiscovery and CoordinatorAnnouncer are no longer
            # imported or instantiated in main.py
            assert not hasattr(vc, 'coordinator_announcer')
            assert not hasattr(vc, 'coordinator_discovery')
        finally:
            _cleanup_vcontroller_mocks(all_patches, saved)


class TestVControllerStopCleansUpDiscovery:
    """VController.stop() no longer needs to stop announcer or discovery.

    Validates: Requirement 4.4 (superseded by TCP heartbeat)
    """

    def test_stop_does_not_call_announcer_stop(self):
        """stop() should not call stop() on coordinator_announcer (no longer instantiated)."""
        VController, mocks, all_patches, saved = _import_vcontroller_with_mocks()
        try:
            config = _make_coordinator_config()
            mocks["src.config.load_config"].return_value = config
            mocks["src.config.get_is_master"].return_value = True
            mocks["ClusterCoordinator"].return_value.wait_for_ready.return_value = True

            vc = VController()
            vc.local_ip = "10.0.0.1"
            vc._init_cluster_coordinator()

            # CoordinatorAnnouncer no longer exists on vc
            assert not hasattr(vc, 'coordinator_announcer')

            vc.stop()
        finally:
            _cleanup_vcontroller_mocks(all_patches, saved)

    def test_stop_does_not_call_discovery_stop(self):
        """stop() should not call stop() on coordinator_discovery (no longer instantiated)."""
        VController, mocks, all_patches, saved = _import_vcontroller_with_mocks()
        try:
            config = _make_follower_config()
            mocks["src.config.load_config"].return_value = config
            mocks["src.config.get_is_master"].return_value = False
            mocks["ClusterCoordinator"].return_value.wait_for_ready.return_value = True

            vc = VController()
            vc.local_ip = "10.0.0.2"
            vc._init_cluster_coordinator()

            assert not hasattr(vc, 'coordinator_discovery')

            vc.stop()
        finally:
            _cleanup_vcontroller_mocks(all_patches, saved)

    def test_stop_without_init_does_not_raise(self):
        """stop() should not raise when coordinator components are None."""
        VController, mocks, all_patches, saved = _import_vcontroller_with_mocks()
        try:
            mocks["src.config.load_config"].return_value = None

            vc = VController()

            vc.stop()  # Should not raise
        finally:
            _cleanup_vcontroller_mocks(all_patches, saved)
