"""
VMHealthMonitor — periodic background health checker for CloudStack system VMs.

Runs on the coordinator node, compares actual VM distribution against the
optimal placement plan, and recovers missing VMs by re-provisioning locally
then migrating to the target node.

Requirements: 1.1, 1.2, 1.3, 1.4, 5.4, 5.5, 6.2, 6.3, 6.4
"""

import logging
import os
import subprocess
import threading
import time
from typing import Dict, List, Tuple

from .config import load_config

logger = logging.getLogger(__name__)

DEFAULT_HEALTH_CHECK_INTERVAL = 60.0


class VMHealthMonitor:
    """Periodic VM health monitor that detects and recovers missing VMs.

    Runs in a dedicated daemon thread on the coordinator node. Each cycle
    compares the actual VM distribution against the placement plan and
    triggers recovery for any missing VMs.
    """

    def __init__(
        self,
        rebalancer,
        vm_lifecycle,
        provisioner,
        cluster_coordinator,
        local_ip: str,
        health_check_interval: float = DEFAULT_HEALTH_CHECK_INTERVAL,
    ):
        """
        Args:
            rebalancer: VMRebalancer instance for distribution, placement, and migration.
            vm_lifecycle: VMLifecycle instance for provisioning VMs.
            provisioner: VMProvisioner instance for wait_for_vm_ready().
            cluster_coordinator: ClusterCoordinator for nodes and operation lock.
            local_ip: Coordinator node's management IP.
            health_check_interval: Seconds between checks (default 60).
        """
        self._rebalancer = rebalancer
        self._vm_lifecycle = vm_lifecycle
        self._provisioner = provisioner
        self._cluster_coordinator = cluster_coordinator
        self._local_ip = local_ip

        # Allow env var override (Req 1.3)
        env_interval = os.environ.get("VM_HEALTH_CHECK_INTERVAL")
        if env_interval is not None:
            try:
                self._interval = float(env_interval)
            except (ValueError, TypeError):
                logger.warning(
                    "Invalid VM_HEALTH_CHECK_INTERVAL '%s', using default %.1fs",
                    env_interval,
                    health_check_interval,
                )
                self._interval = health_check_interval
        else:
            self._interval = health_check_interval

        self._running = False
        self._thread: threading.Thread = None
        self._check_lock = threading.Lock()  # Overlap prevention (Req 5.4)
        self._has_operation_lock = False

    def start(self) -> None:
        """Start the background health check thread. (Req 6.4)"""
        if self._running:
            logger.warning("VMHealthMonitor is already running")
            return

        self._running = True
        self._thread = threading.Thread(
            target=self._run_loop, name="vm-health-monitor", daemon=True
        )
        self._thread.start()
        logger.info(
            "VMHealthMonitor started (interval=%.1fs, coordinator=%s)",
            self._interval,
            self._local_ip,
        )

    def stop(self) -> None:
        """Stop the background thread within 10 seconds. (Req 6.2, 6.3, 6.4)"""
        self._running = False

        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=10.0)

        # Release any held operation lock (Req 6.3)
        if self._has_operation_lock:
            try:
                self._cluster_coordinator.release_operation_lock("vm_health_recovery")
                self._has_operation_lock = False
            except Exception:
                logger.error(
                    "VMHealthMonitor: failed to release operation lock on stop",
                    exc_info=True,
                )

        logger.info("VMHealthMonitor stopped")

    def _run_loop(self) -> None:
        """Main loop: sleep then run a health check cycle. (Req 1.1, 5.5)"""
        while self._running:
            time.sleep(self._interval)
            if not self._running:
                break
            try:
                self._run_health_check()
            except Exception:
                logger.error(
                    "VMHealthMonitor: unhandled error in health check cycle",
                    exc_info=True,
                )

    # -- Stubs for subsequent tasks --

    def _run_health_check(self) -> None:
        """Single health check cycle: compare, detect, recover.

        Acquires the overlap lock to prevent re-entrant checks (Req 5.4).
        Retrieves cluster nodes, loads config, computes distribution and
        placement plan, then identifies and recovers missing VMs.

        Requirements: 1.5, 2.1, 2.2, 2.3, 2.4, 2.5, 5.1, 5.2, 5.3
        """
        # Overlap prevention — skip if a check is already running (Req 5.4)
        if not self._check_lock.acquire(blocking=False):
            logger.info("VMHealthMonitor: health check already running, skipping")
            return

        try:
            # Skip if a manual failover/shutdown is in progress
            if os.path.exists('/var/lib/vcontroller/failover.lock'):
                logger.info("VMHealthMonitor: failover lock detected, skipping health check")
                return

            logger.info("VMHealthMonitor: starting health check cycle")  # Req 1.5

            # Get cluster nodes (Req 2.1)
            node_ips = self._cluster_coordinator.get_vcontroller_nodes()
            nodes = [{'ip': ip} for ip in node_ips]

            if not nodes:
                logger.warning("VMHealthMonitor: no cluster nodes found, skipping")
                return

            # Load config (Req 2.2)
            config = load_config()
            if not config:
                logger.warning("VMHealthMonitor: no configuration found, skipping")
                return

            # Get actual distribution and expected placement (Req 2.1, 2.2)
            distribution = self._rebalancer.get_vm_distribution(nodes)
            placement = self._rebalancer.calculate_optimal_placement(nodes, config)

            # Safety check: if any node is unreachable (returned None from
            # get_vm_distribution), we cannot trust the distribution data.
            # Recovering VMs based on incomplete data would create duplicates.
            unreachable = [
                ip for ip in distribution
                if distribution[ip] is None
            ]
            if unreachable:
                logger.warning(
                    "VMHealthMonitor: nodes %s are unreachable — "
                    "deferring recovery to avoid duplicates",
                    unreachable,
                )
                return

            # Identify missing VMs (Req 2.3)
            missing_vms = self._find_missing_vms(distribution, placement)

            if not missing_vms:
                logger.info("VMHealthMonitor: all VMs healthy, no recovery needed")
                return

            # Log each missing VM (Req 2.5)
            for mv in missing_vms:
                logger.warning(
                    "VMHealthMonitor: missing VM %s (type=%s) expected on node %s",
                    mv['vm_name'], mv['vm_type'], mv['target_node'],
                )

            # Acquire operation lock before recovery (Req 5.1, 5.3)
            if not self._cluster_coordinator.acquire_operation_lock(
                "vm_health_recovery", self._local_ip
            ):
                logger.warning(
                    "VMHealthMonitor: could not acquire operation lock, "
                    "deferring recovery to next cycle"
                )
                return

            # Sort missing VMs by recovery priority.
            # HA mode: haproxy first, then mysql, then management.
            # Standalone: mysql first, then management, then haproxy.
            if config.get('ha_mode'):
                priority = {'haproxy': 0, 'mysql': 1, 'management': 2}
            else:
                priority = {'mysql': 0, 'management': 1, 'haproxy': 2}
            missing_vms.sort(key=lambda mv: priority.get(mv['vm_type'], 99))

            self._has_operation_lock = True
            try:
                recovered = []
                for mv in missing_vms:
                    if not self._running:
                        logger.info("VMHealthMonitor: stopping, aborting remaining recoveries")
                        break
                    if self._recover_vm(mv, config):
                        recovered.append(mv)

                # --- Ansible configuration phase ---
                # Recovered VMs are bare OS images; run the appropriate
                # Ansible playbooks so they become functional.
                if recovered:
                    self._configure_recovered_vms(recovered, config)
            finally:
                # Always release the operation lock (Req 5.2)
                self._cluster_coordinator.release_operation_lock("vm_health_recovery")
                self._has_operation_lock = False
        finally:
            self._check_lock.release()

    def _find_missing_vms(
        self,
        distribution: Dict[str, List[str]],
        placement: Dict[str, List[str]],
    ) -> List[Dict]:
        """Compare distribution against placement plan, return missing VMs.

        For non-MySQL VMs the check is a simple set difference: any VM name
        present in the placement plan but absent from the distribution is
        missing.

        For MySQL slots the placement plan uses the generic token ``'mysql'``
        instead of concrete names like ``cloudstack-mysql-2``.  We therefore:
        1. Count the total number of ``'mysql'`` slots across all nodes.
        2. Build the full expected set (``cloudstack-mysql-1`` … ``cloudstack-mysql-N``).
        3. Collect every ``cloudstack-mysql-*`` VM that actually exists in the
           distribution (on any node).
        4. The missing MySQL VMs are the set difference of expected minus
           existing.
        5. Each missing MySQL VM is assigned to a node that still has
           unfilled mysql slots.

        Returns a list of dicts:
            {'vm_name': str, 'vm_type': str, 'index': int, 'target_node': str}

        Requirements: 2.3, 7.1
        """
        missing: List[Dict] = []

        # Flatten distribution into a set of all existing VM names
        all_existing_vms: set = set()
        for vms in distribution.values():
            all_existing_vms.update(vms)

        # -- Non-MySQL VMs: exact name match set difference --
        for node_ip, planned_vms in placement.items():
            for vm_name in planned_vms:
                if vm_name == 'mysql':
                    continue  # handled separately below
                if vm_name not in all_existing_vms:
                    vm_type, index = self._parse_vm_name(vm_name)
                    missing.append({
                        'vm_name': vm_name,
                        'vm_type': vm_type,
                        'index': index,
                        'target_node': node_ip,
                    })

        # -- MySQL slot resolution --
        # Count total mysql slots in the placement plan
        total_mysql_slots = sum(
            vms.count('mysql') for vms in placement.values()
        )

        if total_mysql_slots == 0:
            return missing

        # Build the full expected set of MySQL VM names
        expected_mysql = {
            f'cloudstack-mysql-{i}' for i in range(1, total_mysql_slots + 1)
        }

        # Collect all existing MySQL VMs across the cluster
        existing_mysql: set = set()
        existing_mysql_per_node: Dict[str, int] = {}
        for node_ip, vms in distribution.items():
            node_mysql = [v for v in vms if v.startswith('cloudstack-mysql-')]
            existing_mysql.update(node_mysql)
            existing_mysql_per_node[node_ip] = len(node_mysql)

        # Determine which specific MySQL VM names are missing cluster-wide
        missing_mysql_names = sorted(expected_mysql - existing_mysql)

        if not missing_mysql_names:
            return missing

        # Assign each missing MySQL VM to a node that has unfilled slots.
        # Build a list of (node_ip, deficit) pairs.
        node_deficits: List[Tuple[str, int]] = []
        for node_ip, planned_vms in placement.items():
            slots_needed = planned_vms.count('mysql')
            slots_filled = existing_mysql_per_node.get(node_ip, 0)
            deficit = slots_needed - slots_filled
            if deficit > 0:
                node_deficits.append((node_ip, deficit))

        # Distribute missing MySQL VMs across nodes with deficits
        name_iter = iter(missing_mysql_names)
        for node_ip, deficit in node_deficits:
            for _ in range(deficit):
                try:
                    mysql_vm_name = next(name_iter)
                except StopIteration:
                    break
                vm_type, index = self._parse_vm_name(mysql_vm_name)
                missing.append({
                    'vm_name': mysql_vm_name,
                    'vm_type': vm_type,
                    'index': index,
                    'target_node': node_ip,
                })

        return missing

    def _recover_vm(self, missing: Dict, config: dict) -> bool:
        """Provision a missing VM locally and migrate to target node.

        Dispatches to the correct VMLifecycle provisioning method based on
        ``vm_type``, then migrates the VM to the target node if it differs
        from the coordinator.

        For MySQL VMs the correct ``ha_mysql_ips`` entry is set in a config
        copy before provisioning, and ``wait_for_vm_ready()`` is called
        before migration (Req 7.1, 7.2).

        Returns True on full success, False on any failure.

        Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 4.1, 4.2, 4.3, 4.4, 7.1, 7.2, 7.3
        """
        vm_name = missing['vm_name']
        vm_type = missing['vm_type']
        index = missing['index']
        target_node = missing['target_node']

        # --- Provisioning phase ---
        try:
            if vm_type == 'management':
                success = self._vm_lifecycle.provision_management_server(config, vm_name, index)
            elif vm_type == 'mysql':
                # Set the correct ha_mysql_ips entry for cloud-init (Req 7.1)
                config_copy = config.copy()
                mysql_ips = config.get('ha_mysql_ips', [])
                if mysql_ips and index > 0 and index <= len(mysql_ips):
                    config_copy['mysql_ip'] = mysql_ips[index - 1]
                success = self._vm_lifecycle.provision_mysql_server_ha(config_copy, vm_name, index)
            elif vm_type == 'haproxy':
                success = self._vm_lifecycle.provision_haproxy_server(config, vm_name, index)
            else:
                logger.error(
                    "VMHealthMonitor: unknown vm_type '%s' for %s, skipping",
                    vm_type, vm_name,
                )
                return False

            if not success:
                logger.error(
                    "VMHealthMonitor: provisioning failed for %s (type=%s)",
                    vm_name, vm_type,
                )
                return False

            logger.info(
                "VMHealthMonitor: successfully provisioned %s (type=%s) on coordinator",
                vm_name, vm_type,
            )
        except Exception:
            logger.error(
                "VMHealthMonitor: exception during provisioning of %s",
                vm_name, exc_info=True,
            )
            return False

        # --- MySQL readiness wait (Req 7.2) ---
        if vm_type == 'mysql':
            mysql_ips = config.get('ha_mysql_ips', [])
            if mysql_ips and index > 0 and index <= len(mysql_ips):
                mysql_ip = mysql_ips[index - 1]
                logger.info(
                    "VMHealthMonitor: waiting for MySQL VM %s (%s) to become ready",
                    vm_name, mysql_ip,
                )
                try:
                    if not self._provisioner.wait_for_vm_ready(mysql_ip):
                        logger.error(
                            "VMHealthMonitor: MySQL VM %s did not become ready",
                            vm_name,
                        )
                        return False
                except Exception:
                    logger.error(
                        "VMHealthMonitor: exception waiting for MySQL VM %s readiness",
                        vm_name, exc_info=True,
                    )
                    return False

        # --- Migration phase (Req 4.1, 4.2, 4.3, 4.4) ---
        if target_node == self._local_ip:
            logger.info(
                "VMHealthMonitor: %s already on coordinator %s, skipping migration",
                vm_name, self._local_ip,
            )
            return True

        try:
            migrated = self._rebalancer.migrate_vm(vm_name, self._local_ip, target_node)
            if migrated:
                logger.info(
                    "VMHealthMonitor: successfully migrated %s to %s",
                    vm_name, target_node,
                )
                return True
            else:
                logger.error(
                    "VMHealthMonitor: migration failed for %s from %s to %s",
                    vm_name, self._local_ip, target_node,
                )
                return False
        except Exception:
            logger.error(
                "VMHealthMonitor: exception during migration of %s from %s to %s",
                vm_name, self._local_ip, target_node,
                exc_info=True,
            )
            return False

    def _configure_recovered_vms(self, recovered: List[Dict], config: dict) -> None:
        """Run Ansible playbooks to configure freshly recovered VMs.

        Groups recovered VMs by type and runs the matching playbook for
        each type that was recovered.  Inventory is regenerated first so
        Ansible targets the current VM set.
        """
        ansible = self._vm_lifecycle.ansible_manager

        recovered_types = {mv['vm_type'] for mv in recovered}
        recovered_names = [mv['vm_name'] for mv in recovered]
        logger.info(
            "VMHealthMonitor: configuring recovered VMs with Ansible: %s",
            recovered_names,
        )

        try:
            # Regenerate inventory so Ansible sees current VM IPs
            vm_ips = ansible.get_vm_ips_from_config(config)
            ansible.generate_inventory(config, vm_ips)

            # Remove stale SSH host keys for recovered VMs.
            # A recovered VM has a new host key; the old entry in
            # known_hosts will cause "REMOTE HOST IDENTIFICATION HAS
            # CHANGED" and Ansible will refuse to connect.
            known_hosts = "/var/lib/vcontroller/credentials/known_hosts"
            if os.path.exists(known_hosts):
                for mv in recovered:
                    vm_ip = vm_ips.get(mv['vm_name'])
                    if vm_ip:
                        try:
                            subprocess.run(
                                ["ssh-keygen", "-R", vm_ip, "-f", known_hosts],
                                capture_output=True,
                                text=True,
                                check=False,
                            )
                            logger.info(
                                "VMHealthMonitor: removed stale host key for %s (%s)",
                                mv['vm_name'], vm_ip,
                            )
                        except Exception:
                            logger.warning(
                                "VMHealthMonitor: failed to remove host key for %s (%s)",
                                mv['vm_name'], vm_ip,
                                exc_info=True,
                            )

            # Wait for recovered VMs to be SSH-ready
            for mv in recovered:
                vm_ip = vm_ips.get(mv['vm_name'])
                if vm_ip:
                    logger.info(
                        "VMHealthMonitor: waiting for %s (%s) to be ready",
                        mv['vm_name'], vm_ip,
                    )
                    if not self._provisioner.wait_for_vm_ready(vm_ip):
                        logger.error(
                            "VMHealthMonitor: %s did not become ready, "
                            "skipping Ansible configuration",
                            mv['vm_name'],
                        )
                        return

            if 'mysql' in recovered_types:
                logger.info("VMHealthMonitor: running MySQL Ansible configuration...")
                if not ansible.configure_mysql(config):
                    logger.error("VMHealthMonitor: MySQL Ansible configuration failed")

            if 'management' in recovered_types:
                logger.info("VMHealthMonitor: running management server Ansible configuration...")
                if not ansible.configure_management_servers(config):
                    logger.error("VMHealthMonitor: management server Ansible configuration failed")

            if 'haproxy' in recovered_types:
                logger.info("VMHealthMonitor: running HAProxy Ansible configuration...")
                ansible.run_playbook(
                    'haproxy-keepalived.yml',
                    extra_vars={
                        'ha_vip': config.get('ha_vip', ''),
                        'ha_mgmt_ips': config.get('ha_mgmt_ips', []),
                        'ha_mysql_ips': config.get('ha_mysql_ips', []),
                        'ha_haproxy_ips': config.get('ha_haproxy_ips', []),
                    },
                )

            logger.info("VMHealthMonitor: Ansible configuration complete for recovered VMs")
        except Exception:
            logger.error(
                "VMHealthMonitor: exception during Ansible configuration of recovered VMs",
                exc_info=True,
            )

    def _parse_vm_name(self, vm_name: str) -> Tuple[str, int]:
        """Extract (vm_type, index) from a name like 'cloudstack-management-2'.

        Expects the pattern ``cloudstack-<type>-<index>`` where ``<type>`` is one
        of ``management``, ``mysql``, or ``haproxy`` and ``<index>`` is a
        1-based integer.

        Returns:
            Tuple of (vm_type, index).  For example ``('management', 2)``.
        """
        # Strip the 'cloudstack-' prefix, then split on the last '-' to get
        # the index.  This handles multi-word types if they ever appear.
        prefix = 'cloudstack-'
        name = vm_name[len(prefix):] if vm_name.startswith(prefix) else vm_name
        # Split from the right once to separate type from index
        parts = name.rsplit('-', 1)
        vm_type = parts[0]
        index = int(parts[1]) if len(parts) > 1 else 0
        return vm_type, index

