"""
ElectionManager — coordinator auto-failover election module.

Manages the leader election process when the coordinator node becomes
unreachable. Uses UDP broadcast to discover other follower nodes and
applies the "lowest IP wins" rule to deterministically elect a new
coordinator without split-brain.

Election flow:
    1. HeartbeatClient detects coordinator loss → triggers _on_coordinator_lost
    2. ClusterCoordinator calls ElectionManager.start_election()
    3. ElectionManager broadcasts UDP Election_Message and collects candidates
    4. After Election_Period (30s), the node with the lowest IP is elected
    5. Winner transitions to coordinator role; losers reconnect to new coordinator

Requirements: 1.2, 2.1–2.5, 3.1–3.5, 6.1–6.5, 8.1–8.5, 9.1–9.4
"""

import enum
import logging
import socket
import threading
import time
from typing import Callable, Optional, Set, Tuple

logger = logging.getLogger(__name__)


class ElectionState(enum.Enum):
    """States of the election state machine.

    IDLE     — No election in progress; normal operation.
    ELECTING — UDP broadcast active; collecting candidate IPs.
    DECIDED  — Winner determined; role transition in progress.
    """

    IDLE = "idle"
    ELECTING = "electing"
    DECIDED = "decided"


class ElectionManager:
    """Manages the leader election process after coordinator loss.

    Uses UDP broadcast to discover other follower nodes and applies the
    "lowest IP wins" rule to deterministically elect a new coordinator.
    """

    def __init__(
        self,
        local_ip: str,
        cluster_name: str,
        election_port: int = 5555,
        election_period: float = 30.0,
        on_election_won: Callable[[str], None] = None,
        on_election_lost: Callable[[str], None] = None,
    ):
        """
        Args:
            local_ip: Bu düğümün yönetim IP adresi.
            cluster_name: config.yaml'daki küme adı (filtreleme için).
            election_port: UDP broadcast portu (varsayılan 5555).
            election_period: Seçim süresi saniye cinsinden (varsayılan 30).
            on_election_won: Yerel düğüm kazandığında çağrılır (winner_ip).
            on_election_lost: Başka düğüm kazandığında çağrılır (winner_ip).
        """
        self._local_ip = local_ip
        self._cluster_name = cluster_name
        self._election_port = election_port
        self._election_period = election_period
        self._on_election_won = on_election_won
        self._on_election_lost = on_election_lost

        self._state: ElectionState = ElectionState.IDLE
        self._state_lock: threading.Lock = threading.Lock()

        self._candidates: Set[str] = set()
        self._candidates_lock: threading.Lock = threading.Lock()

        self._cancelled: threading.Event = threading.Event()
        self._election_thread: Optional[threading.Thread] = None

    @property
    def state(self) -> ElectionState:
        """Mevcut seçim durumunu döndürür (thread-safe)."""
        with self._state_lock:
            return self._state

    def start_election(self) -> bool:
        """Seçim sürecini başlatır.

        Zaten bir seçim devam ediyorsa False döner (Gereksinim 6.1).
        Yeni bir thread'de seçim döngüsünü başlatır.

        Returns:
            True: seçim başlatıldı, False: zaten devam eden seçim var.
        """
        with self._state_lock:
            if self._state == ElectionState.ELECTING:
                return False

            self._state = ElectionState.ELECTING

        self._cancelled.clear()

        with self._candidates_lock:
            self._candidates.clear()
            self._candidates.add(self._local_ip)

        self._election_thread = threading.Thread(
            target=self._election_loop,
            daemon=True,
        )
        self._election_thread.start()

        logger.info(
            "Election started for cluster '%s' with local IP %s",
            self._cluster_name,
            self._local_ip,
        )

        return True

    def cancel_election(self) -> None:
        """Devam eden seçimi iptal eder (eski koordinatör geri döndüğünde).

        Gereksinim 6.4: Eski koordinatör erişilebilir hale gelirse
        seçim iptal edilir. Durum ELECTING değilse hiçbir işlem yapılmaz.
        """
        with self._state_lock:
            if self._state != ElectionState.ELECTING:
                return

        logger.info(
            "Cancelling election for cluster '%s'",
            self._cluster_name,
        )

        self._cancelled.set()

        if self._election_thread is not None:
            self._election_thread.join(timeout=5.0)
            if self._election_thread.is_alive():
                logger.warning(
                    "Election thread did not exit within 5 seconds"
                )

    def _election_loop(self) -> None:
        """Seçim thread'inin ana döngüsü.

        1. UDP soketini aç (SO_BROADCAST, SO_REUSEADDR)
        2. Kendi IP'sini broadcast et
        3. Election_Period boyunca gelen mesajları topla
        4. En düşük IP'yi belirle
        5. Callback'i çağır (on_election_won veya on_election_lost)
        6. UDP soketini kapat
        """
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("", self._election_port))
            sock.settimeout(1.0)

            logger.info(
                "Election loop started on port %d for cluster '%s'",
                self._election_port,
                self._cluster_name,
            )

            start_time = time.monotonic()
            last_broadcast_time = 0.0

            while True:
                elapsed = time.monotonic() - start_time
                remaining = self._election_period - elapsed
                if remaining <= 0:
                    break

                # Check cancellation
                if self._cancelled.is_set():
                    logger.info("Election cancelled, exiting election loop")
                    with self._state_lock:
                        self._state = ElectionState.IDLE
                    return

                # Broadcast every 2 seconds
                now = time.monotonic()
                if now - last_broadcast_time >= 2.0:
                    self._broadcast_message(sock)
                    last_broadcast_time = now

                # Receive messages with remaining time (capped to 1s for responsiveness)
                recv_timeout = min(remaining, 1.0)
                self._receive_messages(sock, recv_timeout)

            # Election period expired — determine winner
            with self._candidates_lock:
                candidates = list(self._candidates)

            if not candidates:
                # Should not happen since local_ip is always added, but be safe
                candidates = [self._local_ip]

            # Find the lowest IP
            winner = candidates[0]
            for candidate in candidates[1:]:
                if self.compare_ips(candidate, winner) < 0:
                    winner = candidate

            logger.info(
                "Election finished. Candidates: %s, Winner: %s",
                candidates,
                winner,
            )

            # Set state to DECIDED
            with self._state_lock:
                self._state = ElectionState.DECIDED

            # Call appropriate callback
            if winner == self._local_ip:
                logger.info("This node won the election (IP: %s)", winner)
                if self._on_election_won:
                    self._on_election_won(winner)
            else:
                logger.info(
                    "This node lost the election. Winner: %s", winner
                )
                if self._on_election_lost:
                    self._on_election_lost(winner)

            # Transition to IDLE
            with self._state_lock:
                self._state = ElectionState.IDLE

        except OSError as exc:
            logger.error("Socket error during election: %s", exc)
            with self._state_lock:
                self._state = ElectionState.IDLE
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass

    def _broadcast_message(self, sock: socket.socket) -> None:
        """'cluster_name:election:ip_address' formatında UDP broadcast gönderir."""
        message = self.format_message(self._cluster_name, self._local_ip)
        try:
            sock.sendto(
                message.encode("utf-8"),
                ("<broadcast>", self._election_port),
            )
            logger.debug("Broadcast sent: %s", message)
        except OSError as exc:
            logger.warning("Failed to send broadcast: %s", exc)

    def _receive_messages(self, sock: socket.socket, timeout: float) -> None:
        """Gelen UDP mesajlarını alır ve aday listesine ekler."""
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                data, _addr = sock.recvfrom(1024)
                raw = data.decode("utf-8")
                parsed = self.parse_message(raw)
                if parsed is None:
                    logger.warning("Received invalid election message: %r", raw)
                    continue
                msg_cluster, msg_ip = parsed
                if msg_cluster != self._cluster_name:
                    # Different cluster — silently ignore (Requirement 2.4)
                    continue
                with self._candidates_lock:
                    self._candidates.add(msg_ip)
            except socket.timeout:
                # Normal — no data available within timeout
                return
            except OSError as exc:
                logger.warning("Error receiving election message: %s", exc)
                return

    @staticmethod
    def format_message(cluster_name: str, ip_address: str) -> str:
        """Election_Message oluşturur: 'cluster_name:election:ip_address'

        Args:
            cluster_name: Küme adı (config.yaml'daki cluster_name).
            ip_address: Düğümün yönetim IP adresi.

        Returns:
            'cluster_name:election:ip_address' formatında string.
        """
        return f"{cluster_name}:election:{ip_address}"

    @staticmethod
    def parse_message(raw: str) -> Optional[Tuple[str, str]]:
        """Election_Message ayrıştırır.

        Mesajı ':' ile ayırarak (cluster_name, ip_address) tuple döndürür.
        Geçersiz format veya geçersiz IPv4 adresi için None döner.

        Args:
            raw: Ayrıştırılacak ham mesaj stringi.

        Returns:
            (cluster_name, ip_address) tuple veya geçersizse None.
            IP adresi geçerli IPv4 değilse None döner (Gereksinim 8.5).
        """
        parts = raw.split(":")
        if len(parts) != 3:
            return None

        cluster_name, msg_type, ip_address = parts

        if not cluster_name:
            return None

        if msg_type != "election":
            return None

        # IPv4 validation: 4 octets, each 0-255
        octets = ip_address.split(".")
        if len(octets) != 4:
            return None

        for octet in octets:
            if not octet:
                return None
            # Reject non-digit characters (e.g. negative signs, spaces)
            if not octet.isdigit():
                return None
            value = int(octet)
            if value < 0 or value > 255:
                return None

        return (cluster_name, ip_address)

    @staticmethod
    def ip_to_tuple(ip: str) -> Tuple[int, int, int, int]:
        """IPv4 adresini sayısal tuple'a dönüştürür.

        Args:
            ip: Geçerli bir IPv4 adresi stringi (örn: "192.168.1.10").

        Returns:
            (int, int, int, int) formatında tuple (örn: (192, 168, 1, 10)).
        """
        parts = ip.split(".")
        return (int(parts[0]), int(parts[1]), int(parts[2]), int(parts[3]))

    @staticmethod
    def compare_ips(ip_a: str, ip_b: str) -> int:
        """İki IPv4 adresini sayısal olarak karşılaştırır.

        Her okteti ayrı ayrı karşılaştırır (Gereksinim 9.1).
        String sıralaması değil, oktet bazlı sayısal karşılaştırma yapar.
        Örneğin: 192.168.1.9 < 192.168.1.10 (9 < 10).

        Args:
            ip_a: Birinci IPv4 adresi.
            ip_b: İkinci IPv4 adresi.

        Returns:
            Negatif (a < b), 0 (eşit), pozitif (a > b).
        """
        tuple_a = ElectionManager.ip_to_tuple(ip_a)
        tuple_b = ElectionManager.ip_to_tuple(ip_b)
        if tuple_a < tuple_b:
            return -1
        elif tuple_a > tuple_b:
            return 1
        return 0
