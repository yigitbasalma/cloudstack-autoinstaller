"""
Unit tests for HeartbeatServer.

Validates: Requirements 2.1, 2.4, 2.5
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

from src.heartbeat_server import HeartbeatServer
from src.heartbeat_messages import HeartbeatAck, HeartbeatMessage, serialize, deserialize


def _free_port():
    """Get an ephemeral port that is currently free."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _connect_follower(port, follower_ip="127.0.0.1"):
    """Open a TCP connection to the heartbeat server and return the socket."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(5.0)
    sock.connect(("127.0.0.1", port))
    return sock


def _recv_message(sock):
    """Read one newline-delimited message from a socket."""
    buf = b""
    while b"\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            return None
        buf += chunk
    line, _ = buf.split(b"\n", 1)
    return deserialize(line)


class TestHeartbeatServerStartStop:
    """Server starts, binds, and stops cleanly."""

    def test_start_and_stop(self):
        port = _free_port()
        lost = []
        server = HeartbeatServer(
            bind_ip="127.0.0.1",
            port=port,
            interval=1.0,
            follower_timeout=30.0,
            on_follower_lost=lambda ip: lost.append(ip),
        )
        server.start()
        try:
            # Server should be listening — verify by connecting
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(2.0)
            sock.connect(("127.0.0.1", port))
            sock.close()
        finally:
            server.stop()

    def test_stop_without_start(self):
        """Calling stop on a server that was never started should not raise."""
        server = HeartbeatServer(
            bind_ip="127.0.0.1",
            port=0,
            interval=1.0,
            follower_timeout=30.0,
            on_follower_lost=lambda ip: None,
        )
        server.stop()  # Should not raise


class TestHeartbeatServerAcceptsConnections:
    """Server accepts follower connections and tracks them."""

    def test_follower_appears_in_connected(self):
        port = _free_port()
        server = HeartbeatServer(
            bind_ip="127.0.0.1",
            port=port,
            interval=1.0,
            follower_timeout=30.0,
            on_follower_lost=lambda ip: None,
        )
        server.start()
        try:
            sock = _connect_follower(port)
            # Give the accept thread time to register the follower
            time.sleep(0.3)
            followers = server.get_connected_followers()
            assert "127.0.0.1" in followers
            sock.close()
        finally:
            server.stop()

    def test_server_sends_heartbeat_message(self):
        port = _free_port()
        server = HeartbeatServer(
            bind_ip="127.0.0.1",
            port=port,
            interval=0.5,
            follower_timeout=30.0,
            on_follower_lost=lambda ip: None,
        )
        server.start()
        try:
            sock = _connect_follower(port)
            msg = _recv_message(sock)
            assert isinstance(msg, HeartbeatMessage)
            assert msg.type == "heartbeat"
            assert msg.sender_ip == "127.0.0.1"
            sock.close()
        finally:
            server.stop()

    def test_get_connected_followers_empty_initially(self):
        port = _free_port()
        server = HeartbeatServer(
            bind_ip="127.0.0.1",
            port=port,
            interval=1.0,
            follower_timeout=30.0,
            on_follower_lost=lambda ip: None,
        )
        server.start()
        try:
            assert server.get_connected_followers() == set()
        finally:
            server.stop()


class TestHeartbeatServerFollowerTimeout:
    """Server detects follower timeout and calls on_follower_lost."""

    def test_follower_timeout_triggers_callback(self):
        """A follower that stays connected but never acks should time out."""
        port = _free_port()
        lost_ips = []
        event = threading.Event()

        def on_lost(ip):
            lost_ips.append(ip)
            event.set()

        server = HeartbeatServer(
            bind_ip="127.0.0.1",
            port=port,
            interval=0.2,
            follower_timeout=0.5,
            on_follower_lost=on_lost,
        )
        server.start()
        try:
            # Connect and keep the socket open but never send acks.
            # The server will keep sending heartbeats; the follower
            # just reads them without responding, so last_seen goes stale.
            sock = _connect_follower(port)
            sock.settimeout(0.1)

            # Drain incoming heartbeats without acking for long enough
            # to exceed the follower_timeout
            deadline = time.time() + 5.0
            while not event.is_set() and time.time() < deadline:
                try:
                    sock.recv(4096)
                except socket.timeout:
                    pass
                time.sleep(0.05)

            assert "127.0.0.1" in lost_ips
            sock.close()
        finally:
            server.stop()

    def test_follower_not_lost_when_acking(self):
        """A follower that sends acks should not be reported as lost."""
        port = _free_port()
        lost_ips = []

        server = HeartbeatServer(
            bind_ip="127.0.0.1",
            port=port,
            interval=0.3,
            follower_timeout=1.0,
            on_follower_lost=lambda ip: lost_ips.append(ip),
        )
        server.start()
        try:
            sock = _connect_follower(port)
            # Receive and ack a few heartbeats
            for _ in range(3):
                msg = _recv_message(sock)
                if msg and isinstance(msg, HeartbeatMessage):
                    ack = HeartbeatAck(sender_ip="127.0.0.1", timestamp=time.time())
                    sock.sendall(serialize(ack))

            assert len(lost_ips) == 0
            sock.close()
        finally:
            server.stop()


class TestHeartbeatServerCleanShutdown:
    """Server cleans up connections on stop."""

    def test_stop_closes_follower_connections(self):
        port = _free_port()
        server = HeartbeatServer(
            bind_ip="127.0.0.1",
            port=port,
            interval=0.5,
            follower_timeout=30.0,
            on_follower_lost=lambda ip: None,
        )
        server.start()
        sock = _connect_follower(port)
        time.sleep(0.3)
        assert len(server.get_connected_followers()) > 0

        server.stop()
        assert server.get_connected_followers() == set()
        sock.close()
