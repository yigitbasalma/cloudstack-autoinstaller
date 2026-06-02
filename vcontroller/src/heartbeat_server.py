"""
TCP heartbeat server for the coordinator node.

Accepts connections from followers, sends periodic HeartbeatMessage,
receives HeartbeatAck responses, and tracks last-seen timestamps.
Triggers on_follower_lost callback when a follower exceeds the timeout.

Requirements: 2.1, 2.4, 2.5
"""

import logging
import socket
import threading
import time
from typing import Callable, Dict, Set

from src.heartbeat_messages import (
    HeartbeatMessage,
    HeartbeatAck,
    serialize,
    deserialize,
)

logger = logging.getLogger(__name__)


class HeartbeatServer:
    """TCP server on the coordinator that manages follower heartbeats.

    Accepts incoming TCP connections from followers, sends periodic
    heartbeat messages, receives acks, and detects follower timeouts.
    """

    def __init__(
        self,
        bind_ip: str,
        port: int,
        interval: float,
        follower_timeout: float,
        on_follower_lost: Callable[[str], None],
        on_follower_connected: Callable[[str], None] = None,
    ):
        """
        Args:
            bind_ip: IP address to bind the TCP server socket.
            port: TCP port number.
            interval: Seconds between heartbeat sends.
            follower_timeout: Seconds before declaring a follower dead.
            on_follower_lost: Callback invoked with follower IP when it times out.
            on_follower_connected: Callback invoked with follower IP when it first connects.
        """
        self._bind_ip = bind_ip
        self._port = port
        self._interval = interval
        self._follower_timeout = follower_timeout
        self._on_follower_lost = on_follower_lost
        self._on_follower_connected = on_follower_connected

        self._server_socket: socket.socket = None
        self._running = False
        self._lock = threading.Lock()

        # follower_ip -> {"socket": sock, "last_seen": timestamp}
        self._followers: Dict[str, dict] = {}
        # Track which followers have already been reported as lost
        self._lost_followers: Set[str] = set()

        self._accept_thread: threading.Thread = None
        self._checker_thread: threading.Thread = None

    def start(self):
        """Start the TCP server and background threads."""
        self._server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server_socket.settimeout(1.0)
        self._server_socket.bind((self._bind_ip, self._port))
        self._server_socket.listen(16)
        self._running = True

        self._accept_thread = threading.Thread(
            target=self._accept_loop, name="hb-server-accept", daemon=True
        )
        self._accept_thread.start()

        self._checker_thread = threading.Thread(
            target=self._timeout_checker_loop, name="hb-server-checker", daemon=True
        )
        self._checker_thread.start()

        logger.info(
            "HeartbeatServer started on %s:%d (interval=%.1fs, timeout=%.1fs)",
            self._bind_ip, self._port, self._interval, self._follower_timeout,
        )

    def stop(self):
        """Stop the server and clean up all connections."""
        self._running = False

        # Close the server socket to unblock accept()
        if self._server_socket:
            try:
                self._server_socket.close()
            except OSError:
                pass

        # Close all follower connections
        with self._lock:
            for ip, info in self._followers.items():
                try:
                    info["socket"].close()
                except OSError:
                    pass
            self._followers.clear()
            self._lost_followers.clear()

        # Wait for threads to finish
        if self._accept_thread and self._accept_thread.is_alive():
            self._accept_thread.join(timeout=3.0)
        if self._checker_thread and self._checker_thread.is_alive():
            self._checker_thread.join(timeout=3.0)

        logger.info("HeartbeatServer stopped")

    def get_connected_followers(self) -> Set[str]:
        """Return the set of currently connected follower IPs."""
        with self._lock:
            return set(self._followers.keys())

    # ---- internal threads ----

    def _accept_loop(self):
        """Accept incoming follower connections."""
        while self._running:
            try:
                conn, addr = self._server_socket.accept()
                follower_ip = addr[0]
                conn.settimeout(2.0)
                logger.info("HeartbeatServer: follower connected from %s", follower_ip)

                with self._lock:
                    # Close any existing connection from the same IP
                    is_new = follower_ip not in self._followers
                    if not is_new:
                        try:
                            self._followers[follower_ip]["socket"].close()
                        except OSError:
                            pass
                    self._followers[follower_ip] = {
                        "socket": conn,
                        "last_seen": time.time(),
                    }
                    self._lost_followers.discard(follower_ip)

                # Notify about newly connected follower (outside lock).
                # Run in a separate thread so that long-running callbacks
                # (e.g. VM rebalancing / migration) do not block the
                # accept loop and starve heartbeat processing.
                if is_new and self._on_follower_connected:
                    cb_thread = threading.Thread(
                        target=self._safe_follower_connected_cb,
                        args=(follower_ip,),
                        name=f"hb-follower-cb-{follower_ip}",
                        daemon=True,
                    )
                    cb_thread.start()

                handler = threading.Thread(
                    target=self._handle_follower,
                    args=(follower_ip, conn),
                    name=f"hb-server-{follower_ip}",
                    daemon=True,
                )
                handler.start()

            except socket.timeout:
                continue
            except OSError:
                if self._running:
                    logger.warning("HeartbeatServer: accept error", exc_info=True)
                break

    def _handle_follower(self, follower_ip: str, conn: socket.socket):
        """Send heartbeats and receive acks for a single follower."""
        buf = b""
        while self._running:
            # Send heartbeat
            try:
                msg = HeartbeatMessage(
                    sender_ip=self._bind_ip,
                    timestamp=time.time(),
                    membership=[],
                )
                conn.sendall(serialize(msg))
            except OSError:
                logger.info(
                    "HeartbeatServer: lost connection to follower %s during send",
                    follower_ip,
                )
                break

            # Wait for ack within the interval window
            deadline = time.time() + self._interval
            while self._running and time.time() < deadline:
                remaining = deadline - time.time()
                if remaining <= 0:
                    break
                try:
                    conn.settimeout(min(remaining, 1.0))
                    chunk = conn.recv(4096)
                    if not chunk:
                        logger.info(
                            "HeartbeatServer: follower %s disconnected", follower_ip
                        )
                        self._remove_follower(follower_ip)
                        return
                    buf += chunk

                    # Process complete newline-delimited messages
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        ack = deserialize(line)
                        if isinstance(ack, HeartbeatAck):
                            with self._lock:
                                if follower_ip in self._followers:
                                    self._followers[follower_ip]["last_seen"] = time.time()
                        elif ack is not None:
                            logger.warning(
                                "HeartbeatServer: unexpected message type from %s",
                                follower_ip,
                            )
                except socket.timeout:
                    continue
                except OSError:
                    logger.info(
                        "HeartbeatServer: lost connection to follower %s during recv",
                        follower_ip,
                    )
                    self._remove_follower(follower_ip)
                    return

        # Thread exiting because server is stopping
        self._remove_follower(follower_ip)

    def _safe_follower_connected_cb(self, follower_ip: str):
        """Run the on_follower_connected callback with error handling."""
        try:
            self._on_follower_connected(follower_ip)
        except Exception:
            logger.error(
                "HeartbeatServer: on_follower_connected callback failed for %s",
                follower_ip, exc_info=True,
            )

    def _remove_follower(self, follower_ip: str):
        """Remove a follower from the tracking dict and close its socket."""
        with self._lock:
            info = self._followers.pop(follower_ip, None)
            if info:
                try:
                    info["socket"].close()
                except OSError:
                    pass

    def _timeout_checker_loop(self):
        """Periodically check for followers that have exceeded the timeout."""
        while self._running:
            time.sleep(min(self._interval, 1.0))
            now = time.time()
            lost = []

            with self._lock:
                for ip, info in list(self._followers.items()):
                    if (now - info["last_seen"]) > self._follower_timeout:
                        if ip not in self._lost_followers:
                            lost.append(ip)
                            self._lost_followers.add(ip)

            for ip in lost:
                logger.warning(
                    "HeartbeatServer: follower %s timed out (>%.1fs)",
                    ip, self._follower_timeout,
                )
                try:
                    self._on_follower_lost(ip)
                except Exception:
                    logger.error(
                        "HeartbeatServer: on_follower_lost callback failed for %s",
                        ip, exc_info=True,
                    )
