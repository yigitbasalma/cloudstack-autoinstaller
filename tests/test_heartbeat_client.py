"""
Unit tests for HeartbeatClient.

Validates: Requirements 2.2, 2.3, 2.5
"""

import os
import socket
import sys
import threading
import time

import pytest

# Add vcontroller to sys.path and clear cached src modules to avoid
# namespace collision with tui/src when running the full test suite.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))
for _k in list(sys.modules.keys()):
    if _k.startswith("src.") or _k == "src":
        sys.modules.pop(_k, None)

from src.heartbeat_client import HeartbeatClient
from src.heartbeat_server import HeartbeatServer
from src.heartbeat_messages import HeartbeatMessage, HeartbeatAck, serialize, deserialize


def _free_port():
    """Get an ephemeral port that is currently free."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class TestHeartbeatClientConnectsAndReceives:
    """Client connects to a HeartbeatServer and receives heartbeats."""

    def test_client_connects_and_becomes_reachable(self):
        port = _free_port()
        lost = []
        server = HeartbeatServer(
            bind_ip="127.0.0.1",
            port=port,
            interval=0.3,
            follower_timeout=30.0,
            on_follower_lost=lambda ip: lost.append(ip),
        )
        server.start()

        restored_events = []
        lost_events = []
        client = HeartbeatClient(
            coordinator_ip="127.0.0.1",
            port=port,
            coordinator_timeout=5.0,
            on_coordinator_lost=lambda: lost_events.append(True),
            on_coordinator_restored=lambda: restored_events.append(True),
        )
        client.start()
        try:
            # Wait for the client to receive at least one heartbeat
            deadline = time.time() + 5.0
            while not client.is_coordinator_reachable() and time.time() < deadline:
                time.sleep(0.1)
            assert client.is_coordinator_reachable()
        finally:
            client.stop()
            server.stop()

    def test_server_sees_client_as_follower(self):
        port = _free_port()
        server = HeartbeatServer(
            bind_ip="127.0.0.1",
            port=port,
            interval=0.3,
            follower_timeout=30.0,
            on_follower_lost=lambda ip: None,
        )
        server.start()

        client = HeartbeatClient(
            coordinator_ip="127.0.0.1",
            port=port,
            coordinator_timeout=5.0,
            on_coordinator_lost=lambda: None,
            on_coordinator_restored=lambda: None,
        )
        client.start()
        try:
            deadline = time.time() + 5.0
            while not server.get_connected_followers() and time.time() < deadline:
                time.sleep(0.1)
            assert "127.0.0.1" in server.get_connected_followers()
        finally:
            client.stop()
            server.stop()


class TestHeartbeatClientCoordinatorTimeout:
    """Client detects when the coordinator becomes unreachable."""

    def test_coordinator_lost_callback_fires(self):
        port = _free_port()
        server = HeartbeatServer(
            bind_ip="127.0.0.1",
            port=port,
            interval=0.2,
            follower_timeout=30.0,
            on_follower_lost=lambda ip: None,
        )
        server.start()

        lost_event = threading.Event()
        client = HeartbeatClient(
            coordinator_ip="127.0.0.1",
            port=port,
            coordinator_timeout=0.8,
            on_coordinator_lost=lambda: lost_event.set(),
            on_coordinator_restored=lambda: None,
        )
        client.start()
        try:
            # Wait until client is receiving heartbeats
            deadline = time.time() + 5.0
            while not client.is_coordinator_reachable() and time.time() < deadline:
                time.sleep(0.1)
            assert client.is_coordinator_reachable()

            # Stop the server to simulate coordinator going down
            server.stop()

            # Wait for the client to detect the timeout
            assert lost_event.wait(timeout=5.0), "on_coordinator_lost was not called"
            assert not client.is_coordinator_reachable()
        finally:
            client.stop()

    def test_is_coordinator_reachable_false_after_timeout(self):
        """is_coordinator_reachable returns False when coordinator is down."""
        port = _free_port()
        server = HeartbeatServer(
            bind_ip="127.0.0.1",
            port=port,
            interval=0.2,
            follower_timeout=30.0,
            on_follower_lost=lambda ip: None,
        )
        server.start()

        client = HeartbeatClient(
            coordinator_ip="127.0.0.1",
            port=port,
            coordinator_timeout=0.8,
            on_coordinator_lost=lambda: None,
            on_coordinator_restored=lambda: None,
        )
        client.start()
        try:
            # Wait for reachable
            deadline = time.time() + 5.0
            while not client.is_coordinator_reachable() and time.time() < deadline:
                time.sleep(0.1)
            assert client.is_coordinator_reachable()

            server.stop()

            # Wait for unreachable
            deadline = time.time() + 5.0
            while client.is_coordinator_reachable() and time.time() < deadline:
                time.sleep(0.1)
            assert not client.is_coordinator_reachable()
        finally:
            client.stop()


class TestHeartbeatClientCoordinatorRestored:
    """Client detects when the coordinator comes back after being lost."""

    def test_coordinator_restored_callback_fires(self):
        port = _free_port()
        server = HeartbeatServer(
            bind_ip="127.0.0.1",
            port=port,
            interval=0.2,
            follower_timeout=30.0,
            on_follower_lost=lambda ip: None,
        )
        server.start()

        lost_event = threading.Event()
        restored_event = threading.Event()
        client = HeartbeatClient(
            coordinator_ip="127.0.0.1",
            port=port,
            coordinator_timeout=0.8,
            on_coordinator_lost=lambda: lost_event.set(),
            on_coordinator_restored=lambda: restored_event.set(),
        )
        client.start()
        try:
            # Wait for reachable
            deadline = time.time() + 5.0
            while not client.is_coordinator_reachable() and time.time() < deadline:
                time.sleep(0.1)
            assert client.is_coordinator_reachable()

            # Kill the server
            server.stop()

            # Wait for lost
            assert lost_event.wait(timeout=5.0), "on_coordinator_lost was not called"

            # Restart the server on the same port
            server2 = HeartbeatServer(
                bind_ip="127.0.0.1",
                port=port,
                interval=0.2,
                follower_timeout=30.0,
                on_follower_lost=lambda ip: None,
            )
            server2.start()

            # Wait for restored
            assert restored_event.wait(timeout=10.0), "on_coordinator_restored was not called"
            assert client.is_coordinator_reachable()

            server2.stop()
        finally:
            client.stop()


class TestHeartbeatClientIsCoordinatorReachable:
    """is_coordinator_reachable reflects current state."""

    def test_initially_not_reachable(self):
        client = HeartbeatClient(
            coordinator_ip="127.0.0.1",
            port=9999,
            coordinator_timeout=5.0,
            on_coordinator_lost=lambda: None,
            on_coordinator_restored=lambda: None,
        )
        assert not client.is_coordinator_reachable()


class TestHeartbeatClientCleanShutdown:
    """Client shuts down cleanly."""

    def test_stop_without_start(self):
        """Calling stop on a client that was never started should not raise."""
        client = HeartbeatClient(
            coordinator_ip="127.0.0.1",
            port=9999,
            coordinator_timeout=5.0,
            on_coordinator_lost=lambda: None,
            on_coordinator_restored=lambda: None,
        )
        client.stop()  # Should not raise

    def test_stop_while_connected(self):
        port = _free_port()
        server = HeartbeatServer(
            bind_ip="127.0.0.1",
            port=port,
            interval=0.3,
            follower_timeout=30.0,
            on_follower_lost=lambda ip: None,
        )
        server.start()

        client = HeartbeatClient(
            coordinator_ip="127.0.0.1",
            port=port,
            coordinator_timeout=5.0,
            on_coordinator_lost=lambda: None,
            on_coordinator_restored=lambda: None,
        )
        client.start()
        try:
            # Wait for connection
            deadline = time.time() + 5.0
            while not client.is_coordinator_reachable() and time.time() < deadline:
                time.sleep(0.1)
            assert client.is_coordinator_reachable()
        finally:
            client.stop()
            server.stop()

    def test_threads_are_daemon(self):
        """Background threads should be daemon threads."""
        port = _free_port()
        server = HeartbeatServer(
            bind_ip="127.0.0.1",
            port=port,
            interval=0.5,
            follower_timeout=30.0,
            on_follower_lost=lambda ip: None,
        )
        server.start()

        client = HeartbeatClient(
            coordinator_ip="127.0.0.1",
            port=port,
            coordinator_timeout=5.0,
            on_coordinator_lost=lambda: None,
            on_coordinator_restored=lambda: None,
        )
        client.start()
        try:
            time.sleep(0.3)
            assert client._recv_thread.daemon
            assert client._monitor_thread.daemon
        finally:
            client.stop()
            server.stop()
