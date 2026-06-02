"""
In-memory membership registry with JSON persistence to disk.

Tracks active VController node IPs. Thread-safe via threading.Lock.
Persists to a JSON file so membership survives restarts.

Requirements: 3.1, 3.2, 3.3, 3.4
"""

import json
import logging
import os
import threading
import time
from typing import Set


class MembershipRegistry:
    """Tracks active VController nodes. Persists to disk.

    Maintains an in-memory set of active node IPs and writes changes
    to a JSON file. On init, attempts to load persisted state from disk.
    If the file is missing or corrupt, starts with an empty set and logs
    a warning.

    Thread-safe via threading.Lock.
    """

    def __init__(self, membership_file: str = '/var/lib/vcontroller/members.json'):
        """
        Args:
            membership_file: Path to the JSON persistence file.
        """
        self._membership_file = membership_file
        self._lock = threading.Lock()
        self._nodes: Set[str] = set()
        self.load()

    def add_node(self, node_ip: str) -> bool:
        """Add a node IP to the active set.

        Persists to disk after adding. (Req 3.1)

        Args:
            node_ip: IP address of the node to add.

        Returns:
            True if the node was newly added, False if already present.
        """
        with self._lock:
            if node_ip in self._nodes:
                return False
            self._nodes.add(node_ip)
            logging.debug("MembershipRegistry: added node %s", node_ip)
        self.persist()
        return True

    def remove_node(self, node_ip: str) -> bool:
        """Remove a node IP from the active set.

        Persists to disk after removing. (Req 3.2)

        Args:
            node_ip: IP address of the node to remove.

        Returns:
            True if the node was removed, False if not present.
        """
        with self._lock:
            if node_ip not in self._nodes:
                return False
            self._nodes.discard(node_ip)
            logging.debug("MembershipRegistry: removed node %s", node_ip)
        self.persist()
        return True

    def get_active_nodes(self) -> Set[str]:
        """Return the current set of active node IPs. (Req 3.3)

        Returns:
            A copy of the active node set.
        """
        with self._lock:
            return set(self._nodes)

    def persist(self):
        """Write the active node set to disk as JSON. (Req 3.4)

        Creates parent directories if they don't exist.
        Logs an error if the write fails but continues with in-memory state.
        """
        with self._lock:
            data = {
                'nodes': sorted(self._nodes),
                'updated_at': time.time(),
            }

        try:
            parent_dir = os.path.dirname(self._membership_file)
            if parent_dir:
                os.makedirs(parent_dir, exist_ok=True)
            with open(self._membership_file, 'w') as f:
                json.dump(data, f, indent=2)
            logging.debug(
                "MembershipRegistry: persisted %d nodes to %s",
                len(data['nodes']), self._membership_file,
            )
        except OSError as e:
            logging.error(
                "MembershipRegistry: failed to persist to %s: %s",
                self._membership_file, e,
            )

    def load(self):
        """Load the active node set from disk. (Req 3.4)

        If the file is missing or corrupt, starts with an empty set
        and logs a warning.
        """
        if not os.path.exists(self._membership_file):
            logging.warning(
                "MembershipRegistry: file not found %s, starting empty",
                self._membership_file,
            )
            return

        try:
            with open(self._membership_file, 'r') as f:
                data = json.load(f)
            nodes = data.get('nodes', [])
            with self._lock:
                self._nodes = set(nodes)
            logging.debug(
                "MembershipRegistry: loaded %d nodes from %s",
                len(self._nodes), self._membership_file,
            )
        except (json.JSONDecodeError, OSError, KeyError, TypeError) as e:
            logging.warning(
                "MembershipRegistry: failed to load %s (%s), starting empty",
                self._membership_file, e,
            )
            with self._lock:
                self._nodes = set()
