"""
Node event handling: process node add/remove events.

Extracted from VController.on_node_added and VController.on_node_removed
(Requirement 1.4).
"""

import logging

from .ceph_manager import CephManager
from .credentials import distribute_credentials_to_node
from .rebalancer import VMRebalancer
from .cluster_coordinator import ClusterCoordinator


class NodeEventHandler:
    """Handle node addition and removal events.

    Accepts ``CephManager``, ``VMRebalancer``, and ``ClusterCoordinator``
    as constructor dependencies so the class can be tested and composed
    independently of the monolithic ``VController``.
    """

    def __init__(
        self,
        ceph_manager: CephManager,
        rebalancer: VMRebalancer,
        cluster_coordinator: ClusterCoordinator,
    ):
        self.ceph_manager = ceph_manager
        self.rebalancer = rebalancer
        self.cluster_coordinator = cluster_coordinator

    def on_node_added(self, node_info: dict, local_ip: str):
        """Handle node addition.

        Extracted from ``VController.on_node_added``.  The caller
        (VController) is responsible for initialising the cluster
        coordinator before invoking this method.

        Args:
            node_info: Dictionary with at least ``ip`` and optionally
                ``hostname`` and ``resources``.
            local_ip: The local node's management IP address.
        """
        logging.info("=== Node Added Event ===")
        logging.info(
            f"Node: {node_info['ip']} ({node_info.get('hostname', 'unknown')})"
        )
        logging.info(
            f"Resources: CPU={node_info.get('resources', {}).get('cpu_count', 'N/A')}, "
            f"RAM={node_info.get('resources', {}).get('memory_total', 0) // (1024**3)}GB"
        )

        # Add to membership registry — if already present, this is a
        # reconnect (e.g. vcontroller restart) not a new node.
        node_ip = node_info['ip']
        if self.cluster_coordinator:
            is_new = self.cluster_coordinator.add_vcontroller_node(node_ip)
            if not is_new:
                logging.info(
                    f"Node {node_ip} already in membership registry, "
                    "skipping onboarding (reconnect)"
                )
                return

        # ONLY COORDINATOR PERFORMS CLUSTER OPERATIONS
        if self.cluster_coordinator and not self.cluster_coordinator.is_coordinator():
            logging.info("I am a follower, skipping cluster operations")
            return

        logging.info("I am the coordinator, processing node addition...")

        # Acquire operation lock
        node_ip = node_info['ip']
        operation_id = f"add_node_{node_ip}"

        if self.cluster_coordinator and not self.cluster_coordinator.acquire_operation_lock(
            operation_id, local_ip
        ):
            logging.warning(f"Operation {operation_id} already in progress")
            return

        try:
            # Distribute credentials to the new node so it has the same
            # SSH keys and passwords.  This enables passwordless SSH for
            # Ceph expansion and Ansible operations.
            logging.info(f"Distributing credentials to {node_ip}...")
            if distribute_credentials_to_node(node_ip):
                logging.info(f"✓ Credentials distributed to {node_ip}")
            else:
                logging.warning(
                    f"Failed to distribute credentials to {node_ip}. "
                    "Ceph join and Ansible operations may require manual key setup."
                )

            # Check Ceph cluster status and adjust replication if needed.
            # NOTE: The joining node adds itself to Ceph (host + OSDs) via
            # join_ceph_cluster().  The coordinator only needs to check if
            # replication should be increased now that a new node is present.
            if self.ceph_manager.is_ceph_available():
                logging.info("Ceph cluster detected, checking replication settings...")

                cluster_size = self.ceph_manager.get_cluster_size()
                health = self.ceph_manager.get_cluster_health()
                logging.info(f"Ceph cluster: {cluster_size} nodes, health: {health}")

                if cluster_size >= 3:
                    self.ceph_manager._increase_replication()
            else:
                logging.info("Ceph not available, skipping Ceph replication check")

        finally:
            # Release lock before rebalancing — rebalance_on_node_add polls
            # the new node for up to 10 minutes waiting for active mode,
            # and holding the lock that long blocks all other operations.
            if self.cluster_coordinator:
                self.cluster_coordinator.release_operation_lock(operation_id)

        # Trigger VM rebalancing (outside operation lock)
        logging.info("Triggering VM rebalancing...")
        all_nodes = self._get_cluster_nodes()
        self.rebalancer.rebalance_on_node_add(node_info, all_nodes=all_nodes)

    def _get_cluster_nodes(self) -> list:
        """Build a node list from the membership registry.

        Returns a list of dicts with at least an 'ip' key, which is the
        format expected by VMRebalancer methods.
        """
        if self.cluster_coordinator is None:
            return []
        node_ips = self.cluster_coordinator.get_vcontroller_nodes()
        return [{'ip': ip} for ip in node_ips]

    def on_node_removed(self, node_info: dict, local_ip: str):
        """Handle node removal.

        Extracted from ``VController.on_node_removed``.  The caller
        (VController) is responsible for initialising the cluster
        coordinator before invoking this method.

        Args:
            node_info: Dictionary with at least ``ip`` and optionally
                ``hostname``.
            local_ip: The local node's management IP address.
        """
        logging.info("=== Node Removed Event ===")
        logging.info(
            f"Node: {node_info['ip']} ({node_info.get('hostname', 'unknown')})"
        )

        # Remove from membership registry
        if self.cluster_coordinator:
            node_ip = node_info['ip']
            self.cluster_coordinator.remove_vcontroller_node(node_ip)

        # ONLY COORDINATOR PERFORMS CLUSTER OPERATIONS
        if self.cluster_coordinator and not self.cluster_coordinator.is_coordinator():
            logging.info("I am a follower, skipping cluster operations")
            return

        logging.info("I am the coordinator, processing node removal...")

        # Acquire operation lock
        node_ip = node_info['ip']
        operation_id = f"remove_node_{node_ip}"

        if self.cluster_coordinator and not self.cluster_coordinator.acquire_operation_lock(
            operation_id, local_ip
        ):
            logging.warning(f"Operation {operation_id} already in progress")
            return

        try:
            # Remove from Ceph cluster (graceful drain)
            if self.ceph_manager.is_ceph_available():
                logging.info("Removing node from Ceph cluster...")

                # Check if in Ceph (query Ceph directly)
                if self.ceph_manager.is_node_in_cluster(node_ip):
                    if self.ceph_manager.remove_node_from_cluster(node_ip):
                        logging.info(f"✓ Node {node_ip} removed from Ceph cluster")

                        # Display cluster status
                        cluster_size = self.ceph_manager.get_cluster_size()
                        health = self.ceph_manager.get_cluster_health()
                        logging.info(f"Ceph cluster: {cluster_size} nodes, health: {health}")
                    else:
                        logging.warning(f"Failed to remove node {node_ip} from Ceph cluster")
                else:
                    logging.info(f"Node {node_ip} not in Ceph cluster")

            # Trigger failover
            logging.info("Triggering failover procedures...")
            all_nodes = self._get_cluster_nodes()
            self.rebalancer.handle_node_failure(node_info, all_nodes=all_nodes)

        finally:
            # Release lock
            if self.cluster_coordinator:
                self.cluster_coordinator.release_operation_lock(operation_id)
