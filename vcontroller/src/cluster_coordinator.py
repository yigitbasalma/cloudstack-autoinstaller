"""
ClusterCoordinator — static coordinator model replacing Raft-based ClusterState.

Coordinator node (is_master=True): runs HeartbeatServer, MembershipRegistry, OperationLock.
Follower node (is_master=False): runs HeartbeatClient.

Provides backward-compatible API so callers in main.py require minimal changes.

Requirements: 1.1, 1.2, 1.5, 5.3, 8.1, 8.2, 8.3
"""

import json
import logging
import os
import socket
import time

from src.config import load_config, save_config
from src.election_manager import ElectionManager
from src.heartbeat_client import HeartbeatClient
from src.heartbeat_server import HeartbeatServer
from src.membership_registry import MembershipRegistry
from src.operation_lock import OperationLock

logger = logging.getLogger(__name__)


class ClusterCoordinator:
    """Static coordinator model. Replaces Raft-based ClusterState.

    Coordinator node: runs HeartbeatServer, MembershipRegistry, OperationLock.
    Follower node: runs HeartbeatClient.
    """

    def __init__(
        self,
        local_ip: str,
        is_master: bool,
        coordinator_ip: str = None,
        heartbeat_port: int = 4321,
        heartbeat_interval: float = 5.0,
        follower_timeout: float = 30.0,
        coordinator_timeout: float = 15.0,
        lock_timeout: float = 300.0,
        membership_file: str = "/var/lib/vcontroller/members.json",
        on_follower_connected: "Callable[[str], None] | None" = None,
        on_follower_lost: "Callable[[str], None] | None" = None,
        on_role_changed: "Callable[[bool], None] | None" = None,
    ):
        """
        Args:
            local_ip: This node's management IP.
            is_master: True if this node is the coordinator (from config.yaml).
            coordinator_ip: The coordinator's IP (required when is_master=False).
            heartbeat_port: TCP port for heartbeat exchange.
            heartbeat_interval: Seconds between heartbeats.
            follower_timeout: Seconds before coordinator considers a follower dead.
            coordinator_timeout: Seconds before follower considers coordinator unreachable.
            lock_timeout: Seconds before auto-releasing a stuck operation lock.
            membership_file: Path to persist membership list.
            on_follower_connected: External callback when a new follower connects.
            on_follower_lost: External callback when a follower is lost.
            on_role_changed: External callback when this node's role changes (True=coordinator, False=follower).
        """
        self._local_ip = local_ip
        self._is_master = is_master

        # Allow env var overrides for tuning in different environments
        self._heartbeat_port = int(os.environ.get('HEARTBEAT_PORT', str(heartbeat_port)))
        heartbeat_interval = float(os.environ.get('HEARTBEAT_INTERVAL', str(heartbeat_interval)))
        follower_timeout = float(os.environ.get('HEARTBEAT_FOLLOWER_TIMEOUT', str(follower_timeout)))
        coordinator_timeout = float(os.environ.get('HEARTBEAT_COORDINATOR_TIMEOUT', str(coordinator_timeout)))
        self._coordinator_timeout = coordinator_timeout
        lock_timeout = float(os.environ.get('OPERATION_LOCK_TIMEOUT', str(lock_timeout)))

        # Store parameters needed for role transitions (follower → coordinator)
        self._heartbeat_interval = heartbeat_interval
        self._follower_timeout = follower_timeout
        self._lock_timeout = lock_timeout
        self._membership_file = membership_file
        self._on_follower_connected = on_follower_connected
        self._on_follower_lost_external = on_follower_lost
        self._on_role_changed = on_role_changed

        # Election manager (initialized when election starts)
        self._election_manager = None

        # Sub-components (set based on role)
        self._heartbeat_server: HeartbeatServer = None
        self._heartbeat_client: HeartbeatClient = None
        self._membership_registry: MembershipRegistry = None
        self._operation_lock: OperationLock = None

        if is_master:
            # Check for an existing active coordinator before starting
            # as coordinator (Req 10.1)
            active_coordinator = self._check_existing_coordinator()
            if active_coordinator is not None:
                # Another coordinator is already active — switch to
                # follower mode to avoid split-brain.
                logger.info(
                    "ClusterCoordinator: active coordinator found at %s, "
                    "switching to follower mode instead of starting as "
                    "coordinator",
                    active_coordinator,
                )
                config = load_config() or {}
                config["is_master"] = False
                config["coordinator_ip"] = active_coordinator
                save_config(config)

                self._is_master = False
                self._coordinator_ip = active_coordinator
                self._heartbeat_client = HeartbeatClient(
                    coordinator_ip=active_coordinator,
                    port=self._heartbeat_port,
                    coordinator_timeout=self._coordinator_timeout,
                    on_coordinator_lost=self._on_coordinator_lost,
                    on_coordinator_restored=self._on_coordinator_restored,
                    local_ip=local_ip,
                )
                self._heartbeat_client.start()
                logger.info(
                    "ClusterCoordinator started in FOLLOWER mode "
                    "(ip=%s, coordinator=%s) [was is_master=true]",
                    local_ip, active_coordinator,
                )
            else:
                # No active coordinator found — proceed as coordinator
                # Coordinator mode (Req 1.1)
                self._coordinator_ip = local_ip
                self._membership_registry = MembershipRegistry(self._membership_file)
                self._operation_lock = OperationLock(default_timeout=self._lock_timeout)
                self._heartbeat_server = HeartbeatServer(
                    bind_ip=local_ip,
                    port=self._heartbeat_port,
                    interval=self._heartbeat_interval,
                    follower_timeout=self._follower_timeout,
                    on_follower_lost=self._on_follower_lost,
                    on_follower_connected=self._on_follower_connected_internal,
                )
                self._heartbeat_server.start()
                logger.info(
                    "ClusterCoordinator started in COORDINATOR mode (ip=%s)",
                    local_ip,
                )
        else:
            # Follower mode (Req 1.2)
            if coordinator_ip is None:
                raise ValueError(
                    "coordinator_ip is required when is_master=False"
                )
            self._coordinator_ip = coordinator_ip
            self._heartbeat_client = HeartbeatClient(
                coordinator_ip=coordinator_ip,
                port=self._heartbeat_port,
                coordinator_timeout=self._coordinator_timeout,
                on_coordinator_lost=self._on_coordinator_lost,
                on_coordinator_restored=self._on_coordinator_restored,
                local_ip=local_ip,
            )
            self._heartbeat_client.start()
            logger.info(
                "ClusterCoordinator started in FOLLOWER mode "
                "(ip=%s, coordinator=%s)",
                local_ip, coordinator_ip,
            )

    # --- Public API (backward-compatible with ClusterState) ---

    def is_coordinator(self) -> bool:
        """True if this node is the coordinator. (Req 1.5)"""
        return self._is_master

    def is_leader(self) -> bool:
        """Backward compat: delegates to is_coordinator(). (Req 5.3)"""
        return self.is_coordinator()

    def get_coordinator_address(self) -> str:
        """Returns the coordinator's IP address."""
        return self._coordinator_ip

    def get_leader(self) -> str:
        """Backward compat: delegates to get_coordinator_address(). (Req 5.3)"""
        return self.get_coordinator_address()

    def add_vcontroller_node(self, node_ip: str) -> bool:
        """Add node to membership registry. Only meaningful on coordinator."""
        if self._membership_registry is not None:
            return self._membership_registry.add_node(node_ip)
        logger.debug(
            "ClusterCoordinator: add_vcontroller_node ignored on follower"
        )
        return False

    def remove_vcontroller_node(self, node_ip: str) -> bool:
        """Remove node from membership registry. Only meaningful on coordinator."""
        if self._membership_registry is not None:
            return self._membership_registry.remove_node(node_ip)
        logger.debug(
            "ClusterCoordinator: remove_vcontroller_node ignored on follower"
        )
        return False

    def get_vcontroller_nodes(self) -> set:
        """Get active node IPs including coordinator. Returns empty set on follower. (Req 5.3)"""
        if self._membership_registry is not None:
            nodes = self._membership_registry.get_active_nodes()
            # Always include the coordinator itself in the node list
            if self._local_ip:
                nodes.add(self._local_ip)
            return nodes
        return set()

    def acquire_operation_lock(
        self, operation_id: str, node_ip: str, timeout: int = 300
    ) -> bool:
        """Acquire local operation lock. Only meaningful on coordinator. (Req 5.3)"""
        if self._operation_lock is not None:
            return self._operation_lock.acquire(operation_id, node_ip, timeout)
        logger.debug(
            "ClusterCoordinator: acquire_operation_lock ignored on follower"
        )
        return False

    def release_operation_lock(self, operation_id: str) -> bool:
        """Release local operation lock. (Req 5.3)"""
        if self._operation_lock is not None:
            return self._operation_lock.release(operation_id)
        return False

    def wait_for_ready(self, timeout: int = 30) -> bool:
        """Wait until heartbeat connections are established.

        Coordinator: waits until HeartbeatServer is started (immediate).
        Follower: waits until HeartbeatClient reports coordinator reachable.

        Returns:
            True if ready within timeout, False otherwise.
        """
        if self._is_master:
            # Coordinator is ready as soon as HeartbeatServer is started
            return True

        # Follower: poll until coordinator is reachable
        deadline = time.time() + timeout
        while time.time() < deadline:
            if (
                self._heartbeat_client is not None
                and self._heartbeat_client.is_coordinator_reachable()
            ):
                return True
            time.sleep(0.25)
        logger.warning(
            "ClusterCoordinator: wait_for_ready timed out after %ds", timeout
        )
        return False

    def stop(self):
        """Shutdown heartbeat threads and connections."""
        if self._heartbeat_server is not None:
            self._heartbeat_server.stop()
        if self._heartbeat_client is not None:
            self._heartbeat_client.stop()
        logger.info("ClusterCoordinator stopped")

    # --- Internal callbacks ---

    def _on_follower_lost(self, follower_ip: str):
        """Called by HeartbeatServer when a follower times out."""
        logger.warning(
            "ClusterCoordinator: follower %s lost, removing from membership",
            follower_ip,
        )
        if self._membership_registry is not None:
            self._membership_registry.remove_node(follower_ip)

        if self._on_follower_lost_external is not None:
            try:
                self._on_follower_lost_external(follower_ip)
            except Exception:
                logger.error(
                    "ClusterCoordinator: on_follower_lost callback failed for %s",
                    follower_ip, exc_info=True,
                )

    def _on_follower_connected_internal(self, follower_ip: str):
        """Called by HeartbeatServer when a new follower connects.

        Checks if the follower is genuinely new (not already in the
        membership registry). Only forwards the event to the external
        callback for new nodes — reconnects are silently ignored.

        The external callback (node_event_handler.on_node_added) is
        responsible for adding the node to the membership registry
        and running the full onboarding flow.
        """
        logger.info(
            "ClusterCoordinator: follower %s connected via heartbeat",
            follower_ip,
        )

        # Check if already known — don't fire the callback for reconnects
        if self._membership_registry is not None:
            if follower_ip in self._membership_registry.get_active_nodes():
                logger.info(
                    "ClusterCoordinator: follower %s already known, skipping node-added event",
                    follower_ip,
                )
                return

        if self._on_follower_connected is not None:
            try:
                self._on_follower_connected(follower_ip)
            except Exception:
                logger.error(
                    "ClusterCoordinator: on_follower_connected callback failed for %s",
                    follower_ip, exc_info=True,
                )

    def _on_coordinator_lost(self):
        """Called by HeartbeatClient when coordinator becomes unreachable.

        Starts the ElectionManager to begin a new coordinator election.
        Reads cluster_name from config.yaml and creates an ElectionManager
        instance with the appropriate callbacks.

        Requirements: 1.2, 1.3
        """
        logger.warning("ClusterCoordinator: coordinator is unreachable")

        # Read cluster_name from config.yaml
        config = load_config() or {}
        cluster_name = config.get("cluster_name", "cloudstack")

        # Create and start ElectionManager
        self._election_manager = ElectionManager(
            local_ip=self._local_ip,
            cluster_name=cluster_name,
            on_election_won=self._on_election_won,
            on_election_lost=self._on_election_lost,
        )
        self._election_manager.start_election()
        logger.info(
            "ClusterCoordinator: election started for cluster '%s'",
            cluster_name,
        )

    def _on_coordinator_restored(self):
        """Called by HeartbeatClient when coordinator comes back.

        If an election is in progress, cancels it since the original
        coordinator is reachable again.

        Requirements: 6.4
        """
        logger.info("ClusterCoordinator: coordinator connection restored")
        if self._election_manager is not None:
            self._election_manager.cancel_election()
            logger.info(
                "ClusterCoordinator: ongoing election cancelled due to coordinator restoration"
            )
            self._election_manager = None

    def _on_election_won(self, winner_ip: str):
        """Called when this node wins the election.

        Transitions this node from follower to coordinator role:
        1. Update config.yaml (is_master=true, coordinator_ip=local_ip)
        2. Stop HeartbeatClient
        3. Create MembershipRegistry, load members.json
        4. Remove old coordinator IP from MembershipRegistry
        5. Create OperationLock
        6. Start HeartbeatServer
        7. Call on_role_changed(True) callback
        8. Update _is_master = True

        Requirements: 4.1, 4.2, 4.3, 4.6, 7.2
        """
        logger.info(
            "ClusterCoordinator: election won (winner_ip=%s), "
            "transitioning to coordinator role",
            winner_ip,
        )

        old_coordinator_ip = self._coordinator_ip

        try:
            # Step 1: Update config.yaml (Req 4.1)
            config = load_config() or {}
            config["is_master"] = True
            config["coordinator_ip"] = self._local_ip
            if not save_config(config):
                logger.error(
                    "ClusterCoordinator: failed to update config.yaml "
                    "during election win, aborting role transition"
                )
                return
            logger.info(
                "ClusterCoordinator: config.yaml updated "
                "(is_master=true, coordinator_ip=%s)",
                self._local_ip,
            )

            # Step 2: Stop HeartbeatClient (Req 4.2)
            if self._heartbeat_client is not None:
                self._heartbeat_client.stop()
                self._heartbeat_client = None
                logger.info("ClusterCoordinator: HeartbeatClient stopped")

            # Step 3: Create MembershipRegistry, load members.json (Req 4.3, 7.2)
            self._membership_registry = MembershipRegistry(self._membership_file)
            logger.info(
                "ClusterCoordinator: MembershipRegistry created from %s",
                self._membership_file,
            )

            # Step 4: Remove old coordinator IP from MembershipRegistry (Req 4.6)
            if old_coordinator_ip and old_coordinator_ip != self._local_ip:
                self._membership_registry.remove_node(old_coordinator_ip)
                logger.info(
                    "ClusterCoordinator: removed old coordinator %s from membership",
                    old_coordinator_ip,
                )

            # Step 5: Create OperationLock
            self._operation_lock = OperationLock(default_timeout=self._lock_timeout)
            logger.info("ClusterCoordinator: OperationLock created")

            # Step 6: Start HeartbeatServer (Req 4.2)
            self._heartbeat_server = HeartbeatServer(
                bind_ip=self._local_ip,
                port=self._heartbeat_port,
                interval=self._heartbeat_interval,
                follower_timeout=self._follower_timeout,
                on_follower_lost=self._on_follower_lost,
                on_follower_connected=self._on_follower_connected_internal,
            )
            self._heartbeat_server.start()
            logger.info("ClusterCoordinator: HeartbeatServer started")

            # Step 7: Call on_role_changed(True) callback
            if self._on_role_changed is not None:
                try:
                    self._on_role_changed(True)
                except Exception:
                    logger.error(
                        "ClusterCoordinator: on_role_changed(True) callback failed",
                        exc_info=True,
                    )

            # Step 8: Update internal state
            self._coordinator_ip = self._local_ip
            self._is_master = True

            logger.info(
                "ClusterCoordinator: successfully transitioned to COORDINATOR mode (ip=%s)",
                self._local_ip,
            )

        except Exception:
            logger.error(
                "ClusterCoordinator: failed during election win role transition",
                exc_info=True,
            )

    def _on_election_lost(self, winner_ip: str):
        """Called when another node wins the election.

        Transitions this node to follow the new coordinator:
        1. Update config.yaml (coordinator_ip=winner_ip, keep is_master=false)
        2. Stop existing HeartbeatClient
        3. Create new HeartbeatClient with winner_ip
        4. Start new HeartbeatClient

        Requirements: 5.1, 5.2, 5.3
        """
        logger.info(
            "ClusterCoordinator: election lost (winner_ip=%s), "
            "reconnecting to new coordinator",
            winner_ip,
        )

        try:
            # Step 1: Update config.yaml (Req 5.1)
            config = load_config() or {}
            config["coordinator_ip"] = winner_ip
            config["is_master"] = False
            if not save_config(config):
                logger.error(
                    "ClusterCoordinator: failed to update config.yaml "
                    "during election lost, aborting reconnection"
                )
                return
            logger.info(
                "ClusterCoordinator: config.yaml updated "
                "(coordinator_ip=%s, is_master=false)",
                winner_ip,
            )

            # Step 2: Stop existing HeartbeatClient (Req 5.2)
            if self._heartbeat_client is not None:
                self._heartbeat_client.stop()
                self._heartbeat_client = None
                logger.info("ClusterCoordinator: old HeartbeatClient stopped")

            # Step 3: Create new HeartbeatClient with winner_ip (Req 5.2)
            self._heartbeat_client = HeartbeatClient(
                coordinator_ip=winner_ip,
                port=self._heartbeat_port,
                coordinator_timeout=self._coordinator_timeout,
                on_coordinator_lost=self._on_coordinator_lost,
                on_coordinator_restored=self._on_coordinator_restored,
                local_ip=self._local_ip,
            )

            # Step 4: Start new HeartbeatClient (Req 5.3)
            self._heartbeat_client.start()
            logger.info(
                "ClusterCoordinator: new HeartbeatClient started "
                "(coordinator=%s)",
                winner_ip,
            )

            # Update internal state
            self._coordinator_ip = winner_ip

            logger.info(
                "ClusterCoordinator: successfully reconnected to new "
                "coordinator %s",
                winner_ip,
            )

        except Exception:
            logger.error(
                "ClusterCoordinator: failed during election lost reconnection",
                exc_info=True,
            )

    def _check_existing_coordinator(self):
        """Check for an active coordinator before starting as coordinator.

        When starting with is_master=true, reads known members from
        members.json and tries a TCP connection to each member on the
        heartbeat port (4321) with a 2-second timeout per member.

        Total check time is capped at 10 seconds.

        Returns:
            The active coordinator's IP address, or None if no active
            coordinator was found.

        Requirements: 10.1, 10.2, 10.3, 10.4, 10.5, 10.6
        """
        logger.info(
            "ClusterCoordinator: checking for existing active coordinator "
            "before starting in coordinator mode"
        )

        # Read known members from members.json
        member_ips = []
        try:
            if os.path.exists(self._membership_file):
                with open(self._membership_file, "r") as f:
                    data = json.load(f)
                member_ips = data.get("nodes", [])
                logger.info(
                    "ClusterCoordinator: loaded %d members from %s",
                    len(member_ips),
                    self._membership_file,
                )
            else:
                logger.info(
                    "ClusterCoordinator: members file %s not found, "
                    "no members to check",
                    self._membership_file,
                )
                return None
        except (json.JSONDecodeError, OSError, KeyError, TypeError) as e:
            logger.warning(
                "ClusterCoordinator: failed to read members file %s: %s",
                self._membership_file,
                e,
            )
            return None

        # Filter out our own IP
        candidates = [ip for ip in member_ips if ip != self._local_ip]

        if not candidates:
            logger.info(
                "ClusterCoordinator: no other members to check, "
                "proceeding as coordinator"
            )
            return None

        # Try TCP connection to each member with a total deadline of 10s
        deadline = time.monotonic() + 10.0

        for member_ip in candidates:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                logger.info(
                    "ClusterCoordinator: 10s deadline reached, "
                    "stopping coordinator check"
                )
                break

            # Per-member timeout: min(2s, remaining time)
            per_member_timeout = min(2.0, remaining)

            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.settimeout(per_member_timeout)
                sock.connect((member_ip, self._heartbeat_port))
                sock.close()

                # Connection succeeded — active coordinator found
                logger.info(
                    "ClusterCoordinator: active coordinator found at %s",
                    member_ip,
                )
                return member_ip

            except (socket.timeout, socket.error, OSError) as e:
                logger.info(
                    "ClusterCoordinator: no active coordinator at %s (%s)",
                    member_ip,
                    e,
                )
                continue

        logger.info(
            "ClusterCoordinator: no active coordinator found, "
            "proceeding as coordinator"
        )
        return None
