"""
Coordinator announcement payload serialization and broadcasting for UDP-based discovery.

Defines AnnouncementPayload dataclass with JSON serialization for
coordinator broadcast announcements, and CoordinatorAnnouncer which
periodically broadcasts the payload on the local subnet.

Follows the same pattern as heartbeat_messages.py and HeartbeatServer.

Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 2.4
"""

import json
import logging
import socket
import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class AnnouncementPayload:
    """UDP broadcast payload announcing coordinator presence.

    Attributes:
        coordinator_ip: IPv4 address of the coordinator.
        cluster_name: Cluster identifier for filtering announcements.
        timestamp: Unix timestamp of the announcement.
        type: Message type discriminator (always "coordinator_announcement").
    """

    coordinator_ip: str
    cluster_name: str
    timestamp: float
    type: str = field(default="coordinator_announcement", init=False)


def serialize_announcement(payload: AnnouncementPayload) -> bytes:
    """Serialize an AnnouncementPayload to JSON bytes.

    Args:
        payload: An AnnouncementPayload instance.

    Returns:
        UTF-8 encoded JSON bytes.
    """
    return json.dumps(asdict(payload)).encode("utf-8")


def deserialize_announcement(data: bytes) -> Optional[AnnouncementPayload]:
    """Deserialize bytes into an AnnouncementPayload.

    Returns None and logs a warning for malformed or unrecognised data.

    Args:
        data: Raw bytes received from UDP.

    Returns:
        An AnnouncementPayload, or None if the data is malformed,
        missing required fields, or has an incorrect type.
    """
    try:
        text = data.decode("utf-8").strip()
        if not text:
            logging.warning("coordinator_announcer: received empty message")
            return None

        obj = json.loads(text)

        if not isinstance(obj, dict):
            logging.warning(
                "coordinator_announcer: expected JSON object, got %s",
                type(obj).__name__,
            )
            return None

        if obj.get("type") != "coordinator_announcement":
            logging.warning(
                "coordinator_announcer: unknown message type %r", obj.get("type")
            )
            return None

        coordinator_ip = obj.get("coordinator_ip")
        cluster_name = obj.get("cluster_name")
        timestamp = obj.get("timestamp")

        if coordinator_ip is None or cluster_name is None or timestamp is None:
            logging.warning(
                "coordinator_announcer: missing required fields in payload"
            )
            return None

        return AnnouncementPayload(
            coordinator_ip=str(coordinator_ip),
            cluster_name=str(cluster_name),
            timestamp=float(timestamp),
        )

    except (
        json.JSONDecodeError,
        UnicodeDecodeError,
        KeyError,
        TypeError,
        ValueError,
    ) as e:
        logging.warning(
            "coordinator_announcer: malformed message discarded: %s", e
        )
        return None


class CoordinatorAnnouncer:
    """Broadcasts coordinator presence via UDP on the local subnet.

    Runs a single daemon thread that sends a JSON announcement payload
    to the broadcast address at a configurable interval. Follows the
    HeartbeatServer lifecycle pattern (start/stop with daemon threads).

    Requirements: 1.1, 1.4, 1.5, 1.6
    """

    def __init__(
        self,
        coordinator_ip: str,
        cluster_name: str,
        port: int = 8200,
        interval: float = 5.0,
    ):
        """
        Args:
            coordinator_ip: This coordinator's IP address.
            cluster_name: Cluster name for filtering announcements.
            port: UDP broadcast port.
            interval: Seconds between broadcasts.
        """
        self._coordinator_ip = coordinator_ip
        self._cluster_name = cluster_name
        self._port = port
        self._interval = interval

        self._running = False
        self._socket: socket.socket = None
        self._thread: threading.Thread = None

    def start(self) -> None:
        """Start the broadcast daemon thread."""
        self._running = True

        self._thread = threading.Thread(
            target=self._broadcast_loop,
            name="coordinator-announcer",
            daemon=True,
        )
        self._thread.start()

        logger.info(
            "CoordinatorAnnouncer started (ip=%s, cluster=%s, port=%d, interval=%.1fs)",
            self._coordinator_ip,
            self._cluster_name,
            self._port,
            self._interval,
        )

    def stop(self) -> None:
        """Stop broadcasting and close the socket."""
        self._running = False

        if self._socket:
            try:
                self._socket.close()
            except OSError:
                pass

        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=self._interval + 1.0)

        logger.info("CoordinatorAnnouncer stopped")

    def _broadcast_loop(self) -> None:
        """Send UDP broadcast announcements until stopped."""
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

        try:
            while self._running:
                payload = AnnouncementPayload(
                    coordinator_ip=self._coordinator_ip,
                    cluster_name=self._cluster_name,
                    timestamp=time.time(),
                )
                data = serialize_announcement(payload)

                try:
                    self._socket.sendto(data, ("<broadcast>", self._port))
                except OSError as e:
                    logger.warning(
                        "CoordinatorAnnouncer: send failed: %s", e
                    )

                # Sleep in small increments so stop() is responsive
                deadline = time.time() + self._interval
                while self._running and time.time() < deadline:
                    time.sleep(min(0.5, deadline - time.time()))
        finally:
            try:
                self._socket.close()
            except OSError:
                pass
