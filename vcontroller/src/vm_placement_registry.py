"""
In-memory VM placement registry with JSON persistence to disk.

Tracks which VMs run on which physical host. Thread-safe via threading.Lock.
Persists to a JSON file so placement data survives restarts.

Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6
"""

import json
import logging
import os
import threading
import time
from typing import Dict, List


class VMPlacementRegistry:
    """Tracks which VMs run on which physical host. Persists to disk.

    Maintains an in-memory dict mapping VM names to {role, host_ip} and
    writes changes to a JSON file. On init, attempts to load persisted
    state from disk. If the file is missing or corrupt, starts with an
    empty dict and logs a warning.

    Thread-safe via threading.Lock.
    """

    def __init__(self, placement_file: str = "/var/lib/vcontroller/vm-placement.json"):
        """
        Args:
            placement_file: Path to the JSON persistence file.
        """
        self._placement_file = placement_file
        self._lock = threading.Lock()
        self._placements: Dict[str, dict] = {}
        self.load()

    def record_placement(self, vm_name: str, role: str, host_ip: str) -> None:
        """Record or update a VM placement entry.

        Persists to disk after recording. (Req 3.1, 3.2)

        Args:
            vm_name: Name of the VM (e.g. "cloudstack-mgmt-1").
            role: Role of the VM (e.g. "management", "mysql", "haproxy").
            host_ip: IP address of the physical host running the VM.
        """
        with self._lock:
            self._placements[vm_name] = {"role": role, "host_ip": host_ip}
            logging.debug("VMPlacementRegistry: recorded %s -> %s on %s", vm_name, role, host_ip)
        self.persist()

    def remove_placement(self, vm_name: str) -> bool:
        """Remove a VM placement entry.

        Persists to disk after removing. (Req 3.5)

        Args:
            vm_name: Name of the VM to remove.

        Returns:
            True if the entry was removed, False if not present.
        """
        with self._lock:
            if vm_name not in self._placements:
                return False
            del self._placements[vm_name]
            logging.debug("VMPlacementRegistry: removed %s", vm_name)
        self.persist()
        return True

    def get_all_placements(self) -> List[dict]:
        """Return list of all VM placement entries. (Req 3.3)

        Returns:
            List of dicts with keys vm_name, role, host_ip.
        """
        with self._lock:
            return [
                {"vm_name": vm_name, "role": entry["role"], "host_ip": entry["host_ip"]}
                for vm_name, entry in self._placements.items()
            ]

    def persist(self) -> None:
        """Write placements to disk as JSON. (Req 3.2, 3.5)

        Creates parent directories if they don't exist.
        Logs an error if the write fails but continues with in-memory state.
        """
        with self._lock:
            data = {
                "placements": {
                    vm_name: {"role": entry["role"], "host_ip": entry["host_ip"]}
                    for vm_name, entry in self._placements.items()
                },
                "updated_at": time.time(),
            }

        try:
            parent_dir = os.path.dirname(self._placement_file)
            if parent_dir:
                os.makedirs(parent_dir, exist_ok=True)
            with open(self._placement_file, "w") as f:
                json.dump(data, f, indent=2)
            logging.debug(
                "VMPlacementRegistry: persisted %d placements to %s",
                len(data["placements"]),
                self._placement_file,
            )
        except OSError as e:
            logging.error(
                "VMPlacementRegistry: failed to persist to %s: %s",
                self._placement_file,
                e,
            )

    def load(self) -> None:
        """Load placements from disk. (Req 3.3, 3.4)

        If the file is missing or corrupt, starts with an empty dict
        and logs a warning.
        """
        if not os.path.exists(self._placement_file):
            logging.warning(
                "VMPlacementRegistry: file not found %s, starting empty",
                self._placement_file,
            )
            return

        try:
            with open(self._placement_file, "r") as f:
                data = json.load(f)
            placements = data.get("placements", {})
            with self._lock:
                self._placements = {
                    vm_name: {"role": entry["role"], "host_ip": entry["host_ip"]}
                    for vm_name, entry in placements.items()
                }
            logging.debug(
                "VMPlacementRegistry: loaded %d placements from %s",
                len(self._placements),
                self._placement_file,
            )
        except (json.JSONDecodeError, OSError, KeyError, TypeError) as e:
            logging.warning(
                "VMPlacementRegistry: failed to load %s (%s), starting empty",
                self._placement_file,
                e,
            )
            with self._lock:
                self._placements = {}
