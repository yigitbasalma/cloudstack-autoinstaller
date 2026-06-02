"""
TCP heartbeat client for follower nodes.

Connects to the coordinator, receives HeartbeatMessage, sends
HeartbeatAck responses, and monitors coordinator liveness.
Triggers callbacks when the coordinator becomes unreachable or
is restored.

Requirements: 2.2, 2.3, 2.5
"""

import logging
import socket
import threading
import time
from typing import Callable

from src.heartbeat_messages import (
    HeartbeatAck,
    HeartbeatMessage,
    serialize,
    deserialize,
)

logger = logging.getLogger(__name__)


class HeartbeatClient:
    """TCP client on a follower node that monitors coordinator liveness.

    Connects to the coordinator's HeartbeatServer, receives periodic
    heartbeat messages, sends acks back, and tracks whether the
    coordinator is reachable. Calls user-supplied callbacks when the
    coordinator becomes unreachable or comes back online.
    """

    def __init__(
        self,
        coordinator_ip: str,
        port: int,
        coordinator_timeout: float,
        on_coordinator_lost: Callable[[], None],
        on_coordinator_restored: Callable[[], None],
        local_ip: str = "127.0.0.1",
    ):
        """
        Args:
            coordinator_ip: IP address of the coordinator node.
            port: TCP port the coordinator's HeartbeatServer listens on.
            coordinator_timeout: Seconds without a heartbeat before the
                coordinator is considered unreachable.
            on_coordinator_lost: Called (once) when the coordinator becomes
                unreachable.
            on_coordinator_restored: Called (once) when the coordinator
                becomes reachable again after being lost.
            local_ip: This follower's IP, used as sender_ip in acks.
        """
        self._coordinator_ip = coordinator_ip
        self._port = port
        self._coordinator_timeout = coordinator_timeout
        self._on_coordinator_lost = on_coordinator_lost
        self._on_coordinator_restored = on_coordinator_restored
        self._local_ip = local_ip

        self._running = False
        self._socket: socket.socket = None
        self._lock = threading.Lock()

        self._last_heartbeat_time: float = 0.0
        self._coordinator_reachable = False
        self._coordinator_was_reachable = False

        self._recv_thread: threading.Thread = None
        self._monitor_thread: threading.Thread = None

    # ---- public API ----

    def start(self):
        """Start the client: connect to coordinator and begin monitoring."""
        self._running = True
        self._last_heartbeat_time = 0.0
        self._coordinator_reachable = False
        self._coordinator_was_reachable = False

        self._recv_thread = threading.Thread(
            target=self._connection_loop,
            name="hb-client-recv",
            daemon=True,
        )
        self._recv_thread.start()

        self._monitor_thread = threading.Thread(
            target=self._monitor_loop,
            name="hb-client-monitor",
            daemon=True,
        )
        self._monitor_thread.start()

        logger.info(
            "HeartbeatClient started (coordinator=%s:%d, timeout=%.1fs)",
            self._coordinator_ip, self._port, self._coordinator_timeout,
        )

    def stop(self):
        """Stop the client and clean up resources."""
        self._running = False
        self._close_socket()

        if self._recv_thread and self._recv_thread.is_alive():
            self._recv_thread.join(timeout=3.0)
        if self._monitor_thread and self._monitor_thread.is_alive():
            self._monitor_thread.join(timeout=3.0)

        logger.info("HeartbeatClient stopped")

    def is_coordinator_reachable(self) -> bool:
        """Return True if the coordinator is currently reachable."""
        return self._coordinator_reachable

    # ---- internal threads ----

    def _connection_loop(self):
        """Connect to coordinator, receive heartbeats, send acks.

        Reconnects with exponential backoff on connection failure.
        """
        backoff = 0.5
        max_backoff = 30.0

        while self._running:
            try:
                self._connect()
                backoff = 0.5  # reset on successful connect
                self._recv_loop()
            except OSError as exc:
                if self._running:
                    logger.warning(
                        "HeartbeatClient: connection to %s:%d failed: %s",
                        self._coordinator_ip, self._port, exc,
                    )
            finally:
                self._close_socket()

            if not self._running:
                break

            # Exponential backoff before reconnect
            sleep_end = time.time() + backoff
            while self._running and time.time() < sleep_end:
                time.sleep(0.1)
            backoff = min(backoff * 2, max_backoff)

    def _connect(self):
        """Establish a TCP connection to the coordinator."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(5.0)
        sock.connect((self._coordinator_ip, self._port))
        with self._lock:
            self._socket = sock
        logger.info(
            "HeartbeatClient: connected to coordinator %s:%d",
            self._coordinator_ip, self._port,
        )

    def _recv_loop(self):
        """Read heartbeats from the coordinator and send acks."""
        buf = b""
        while self._running:
            with self._lock:
                sock = self._socket
            if sock is None:
                break
            try:
                sock.settimeout(1.0)
                chunk = sock.recv(4096)
                if not chunk:
                    logger.info("HeartbeatClient: coordinator closed connection")
                    break
                buf += chunk

                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    msg = deserialize(line)
                    if isinstance(msg, HeartbeatMessage):
                        self._last_heartbeat_time = time.time()
                        self._send_ack(sock)
                    elif msg is not None:
                        logger.warning(
                            "HeartbeatClient: unexpected message type from coordinator"
                        )
            except socket.timeout:
                continue
            except OSError:
                if self._running:
                    logger.info("HeartbeatClient: connection lost during recv")
                break

    def _send_ack(self, sock: socket.socket):
        """Send a HeartbeatAck to the coordinator."""
        try:
            ack = HeartbeatAck(sender_ip=self._local_ip, timestamp=time.time())
            sock.sendall(serialize(ack))
        except OSError:
            if self._running:
                logger.warning("HeartbeatClient: failed to send ack")

    def _monitor_loop(self):
        """Periodically check if the coordinator has timed out."""
        while self._running:
            time.sleep(0.25)
            now = time.time()

            if self._last_heartbeat_time > 0:
                elapsed = now - self._last_heartbeat_time
                if elapsed <= self._coordinator_timeout:
                    # Coordinator is reachable
                    if not self._coordinator_reachable:
                        self._coordinator_reachable = True
                        if self._coordinator_was_reachable:
                            # Was reachable before, lost, now restored
                            logger.info(
                                "HeartbeatClient: coordinator restored"
                            )
                            try:
                                self._on_coordinator_restored()
                            except Exception:
                                logger.error(
                                    "HeartbeatClient: on_coordinator_restored callback failed",
                                    exc_info=True,
                                )
                        self._coordinator_was_reachable = True
                else:
                    # Coordinator timed out
                    if self._coordinator_reachable:
                        self._coordinator_reachable = False
                        logger.warning(
                            "HeartbeatClient: coordinator %s unreachable "
                            "(no heartbeat for %.1fs, timeout=%.1fs)",
                            self._coordinator_ip, elapsed,
                            self._coordinator_timeout,
                        )
                        try:
                            self._on_coordinator_lost()
                        except Exception:
                            logger.error(
                                "HeartbeatClient: on_coordinator_lost callback failed",
                                exc_info=True,
                            )

    def _close_socket(self):
        """Close the TCP socket if open."""
        with self._lock:
            if self._socket:
                try:
                    self._socket.close()
                except OSError:
                    pass
                self._socket = None
