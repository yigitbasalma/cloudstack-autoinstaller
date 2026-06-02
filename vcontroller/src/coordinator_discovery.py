"""
Coordinator discovery listener for follower nodes.

Listens for UDP broadcast announcements from the coordinator and
detects coordinator changes or loss. Follows the HeartbeatClient
lifecycle pattern (daemon threads, threading.Lock, structured logging).

Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 2.7
"""

import logging
import socket
import threading
import time
from typing import Callable, Optional

from src.coordinator_announcer import deserialize_announcement

logger = logging.getLogger(__name__)


class CoordinatorDiscovery:
    """Listens for coordinator UDP broadcast announcements on follower nodes.

    Runs two daemon threads:
    - _listen_loop: receives UDP datagrams, validates, detects coordinator changes
    - _timeout_loop: checks for coordinator loss when no broadcast received

    Invokes callbacks on coordinator change or loss.
    """

    def __init__(
        self,
        cluster_name: str,
        port: int = 8200,
        timeout: float = 30.0,
        on_coordinator_changed: Optional[Callable[[str], None]] = None,
        on_coordinator_lost: Optional[Callable[[], None]] = None,
    ):
        """
        Args:
            cluster_name: Only accept announcements matching this cluster.
            port: UDP port to listen on.
            timeout: Seconds without a broadcast before coordinator is lost.
            on_coordinator_changed: Called with new coordinator IP.
            on_coordinator_lost: Called when no broadcast received for timeout.
        """
        self._cluster_name = cluster_name
        self._port = port
        self._timeout = timeout
        self._on_coordinator_changed = on_coordinator_changed
        self._on_coordinator_lost = on_coordinator_lost

        self._running = False
        self._socket: Optional[socket.socket] = None
        self._lock = threading.Lock()

        self._current_coordinator_ip: Optional[str] = None
        self._last_seen: float = 0.0
        self._coordinator_lost_fired = False

        self._listen_thread: Optional[threading.Thread] = None
        self._timeout_thread: Optional[threading.Thread] = None

    # ---- public API ----

    def start(self) -> None:
        """Start the listener and timeout monitor daemon threads."""
        self._running = True
        self._coordinator_lost_fired = False

        self._listen_thread = threading.Thread(
            target=self._listen_loop,
            name="coordinator-discovery-listen",
            daemon=True,
        )
        self._listen_thread.start()

        self._timeout_thread = threading.Thread(
            target=self._timeout_loop,
            name="coordinator-discovery-timeout",
            daemon=True,
        )
        self._timeout_thread.start()

        logger.info(
            "CoordinatorDiscovery started (cluster=%s, port=%d, timeout=%.1fs)",
            self._cluster_name,
            self._port,
            self._timeout,
        )

    def stop(self) -> None:
        """Stop listening and close the socket."""
        self._running = False

        if self._socket:
            try:
                self._socket.close()
            except OSError:
                pass

        if self._listen_thread and self._listen_thread.is_alive():
            self._listen_thread.join(timeout=3.0)
        if self._timeout_thread and self._timeout_thread.is_alive():
            self._timeout_thread.join(timeout=3.0)

        logger.info("CoordinatorDiscovery stopped")

    def get_current_coordinator(self) -> Optional[str]:
        """Return the currently known coordinator IP, or None."""
        with self._lock:
            return self._current_coordinator_ip

    # ---- internal: process a single payload (used by _listen_loop and testable) ----

    def _process_payload(self, data: bytes) -> None:
        """Validate and process a received UDP datagram.

        Deserializes the data, filters by cluster_name, detects
        coordinator changes, and updates internal state under the lock.
        """
        payload = deserialize_announcement(data)
        if payload is None:
            logger.warning(
                "CoordinatorDiscovery: discarding malformed packet"
            )
            return

        if payload.cluster_name != self._cluster_name:
            logger.warning(
                "CoordinatorDiscovery: discarding packet from cluster %r "
                "(expected %r)",
                payload.cluster_name,
                self._cluster_name,
            )
            return

        new_ip = payload.coordinator_ip

        with self._lock:
            old_ip = self._current_coordinator_ip
            self._current_coordinator_ip = new_ip
            self._last_seen = time.time()
            self._coordinator_lost_fired = False

        if old_ip != new_ip:
            logger.info(
                "CoordinatorDiscovery: coordinator changed %s -> %s",
                old_ip,
                new_ip,
            )
            if self._on_coordinator_changed:
                try:
                    self._on_coordinator_changed(new_ip)
                except Exception:
                    logger.error(
                        "CoordinatorDiscovery: on_coordinator_changed callback failed",
                        exc_info=True,
                    )

    # ---- internal threads ----

    def _listen_loop(self) -> None:
        """Bind UDP socket and receive datagrams until stopped."""
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._socket.settimeout(1.0)
        self._socket.bind(("0.0.0.0", self._port))

        try:
            while self._running:
                try:
                    data, _addr = self._socket.recvfrom(4096)
                    self._process_payload(data)
                except socket.timeout:
                    continue
                except OSError as e:
                    if self._running:
                        logger.warning(
                            "CoordinatorDiscovery: recv failed: %s", e
                        )
        finally:
            try:
                self._socket.close()
            except OSError:
                pass

    def _timeout_loop(self) -> None:
        """Periodically check if the coordinator has timed out."""
        while self._running:
            time.sleep(0.5)

            with self._lock:
                last_seen = self._last_seen
                already_fired = self._coordinator_lost_fired

            if last_seen > 0 and not already_fired:
                elapsed = time.time() - last_seen
                if elapsed > self._timeout:
                    logger.warning(
                        "CoordinatorDiscovery: coordinator lost "
                        "(no broadcast for %.1fs, timeout=%.1fs)",
                        elapsed,
                        self._timeout,
                    )
                    with self._lock:
                        self._coordinator_lost_fired = True

                    if self._on_coordinator_lost:
                        try:
                            self._on_coordinator_lost()
                        except Exception:
                            logger.error(
                                "CoordinatorDiscovery: on_coordinator_lost callback failed",
                                exc_info=True,
                            )
