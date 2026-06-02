"""
VM Rebalancer - Automatically distribute VMs across cluster nodes
"""

import base64
import libvirt
import os
import subprocess
from typing import Dict, List, Optional

from .config import log, load_config, load_state, save_state, get_vm_base_path, SYSTEM_RESERVED_MOUNT
from .credentials import get_ssh_private_key_path, get_mysql_credentials


class MigrationStep:
    """Tracks a completed migration step and its rollback action."""

    def __init__(self, name: str, rollback_fn):
        self.name = name
        self.rollback_fn = rollback_fn  # callable that reverses this step


class MigrationContext:
    """Tracks completed steps during a migration for rollback."""

    def __init__(self, vm_name: str, source: str, dest: str):
        self.vm_name = vm_name
        self.source = source
        self.dest = dest
        self.completed_steps: list[MigrationStep] = []

    def record(self, step: MigrationStep):
        """Record a completed step."""
        self.completed_steps.append(step)

    def rollback(self):
        """Execute rollback in reverse order. Log failures but continue."""
        for step in reversed(self.completed_steps):
            try:
                step.rollback_fn()
            except Exception as e:
                log(f"Rollback failed for step '{step.name}': {e}")


class VMRebalancer:
    """Automatically rebalance VMs across nodes"""
    
    def __init__(self, vm_placement_registry=None):
        self.local_conn = None
        self.vm_placement_registry = vm_placement_registry
        try:
            self.local_conn = libvirt.open('qemu:///system')
        except Exception as e:
            log(f"Error connecting to libvirt: {e}")
    
    def get_local_vms(self) -> List[str]:
        """Get list of VMs on local node"""
        if not self.local_conn:
            return []
        
        try:
            vms = []
            for domain_id in self.local_conn.listDomainsID():
                dom = self.local_conn.lookupByID(domain_id)
                vms.append(dom.name())
            
            # Also get inactive VMs
            for name in self.local_conn.listDefinedDomains():
                vms.append(name)
            
            return vms
        except Exception as e:
            log(f"Error getting local VMs: {e}")
            return []
    
    def get_vms_on_node(self, node_ip: str) -> "List[str] | None":
        """Get list of VMs on remote node.

        Returns a list of VM names on success, or ``None`` if the node
        is unreachable (SSH failure, timeout, non-zero exit).
        """
        try:
            ssh_key = get_ssh_private_key_path()
            result = subprocess.run([
                'ssh', '-i', ssh_key,
                '-o', 'StrictHostKeyChecking=no',
                '-o', 'ConnectTimeout=5',
                f'root@{node_ip}',
                'virsh list --all --name'
            ], capture_output=True, text=True, timeout=10)
            
            if result.returncode == 0:
                vms = [vm.strip() for vm in result.stdout.split('\n') if vm.strip()]
                return vms
            else:
                # Connection refused typically means libvirt is not yet installed
                # (node still provisioning). Log at debug to avoid noise.
                if 'Connection refused' in result.stderr or 'No route to host' in result.stderr:
                    log(f"Node {node_ip} not ready (libvirt unavailable), skipping")
                else:
                    log(f"Error getting VMs from {node_ip}: {result.stderr}")
                return None
        except Exception as e:
            log(f"Error connecting to {node_ip}: {e}")
            return None
    
    def get_vm_distribution(self, nodes: List[dict]) -> Dict[str, "List[str] | None"]:
        """Get current VM distribution across nodes.

        Returns a dict mapping node IP to a list of CloudStack VM names.
        If a node is unreachable, its value is ``None`` (not ``[]``).
        """
        distribution = {}
        
        for node in nodes:
            node_ip = node['ip']
            vms = self.get_vms_on_node(node_ip)
            
            if vms is None:
                distribution[node_ip] = None
            else:
                # Filter CloudStack VMs only
                distribution[node_ip] = [vm for vm in vms if 'cloudstack' in vm.lower()]
        
        return distribution
    
    def calculate_optimal_placement(self, nodes: List[dict], config: dict) -> Dict[str, List[str]]:
        """Calculate optimal VM placement based on HA mode.

        Management and HAProxy VMs are assigned statically by index.
        MySQL VMs use generic ``mysql`` slots instead of specific names
        (e.g. ``cloudstack-mysql-2``) because the actual VM chosen for
        migration depends on the live Group Replication role — see
        ``plan_migrations``.
        """
        placement = {}
        node_count = len(nodes)
        
        log(f"Calculating optimal placement for {node_count} nodes")
        
        if config.get('ha_mode'):
            if node_count >= 3:
                # HA mode - distribute across 3 nodes
                log("HA mode: distributing VMs across 3 nodes")
                sorted_nodes = sorted(nodes, key=lambda x: x['ip'])[:3]
                
                for i, node in enumerate(sorted_nodes):
                    placement[node['ip']] = [
                        f'cloudstack-management-{i+1}',
                        'mysql',  # 1 mysql slot per node
                    ]
                # Distribute 2 haproxy VMs across first 2 nodes
                placement[sorted_nodes[0]['ip']].append('cloudstack-haproxy-1')
                placement[sorted_nodes[1]['ip']].append('cloudstack-haproxy-2')
            elif node_count == 2:
                # HA mode with 2 nodes — spread VMs across both
                log("HA mode: distributing VMs across 2 nodes")
                sorted_nodes = sorted(nodes, key=lambda x: x['ip'])
                
                # Node 1: 2 mgmt, 2 mysql slots, 1 haproxy
                placement[sorted_nodes[0]['ip']] = [
                    'cloudstack-management-1',
                    'cloudstack-management-3',
                    'mysql',
                    'mysql',
                    'cloudstack-haproxy-2',
                ]
                # Node 2: 1 mgmt, 1 mysql slot, 1 haproxy
                placement[sorted_nodes[1]['ip']] = [
                    'cloudstack-management-2',
                    'mysql',
                    'cloudstack-haproxy-1',
                ]
            else:
                # HA mode single node — keep everything local
                log("HA mode single node: keeping all VMs on first node")
                placement[nodes[0]['ip']] = [
                    'cloudstack-management-1',
                    'cloudstack-management-2',
                    'cloudstack-management-3',
                    'mysql',
                    'mysql',
                    'mysql',
                    'cloudstack-haproxy-1',
                    'cloudstack-haproxy-2',
                ]
        else:
            # Standalone mode — all CloudStack VMs stay on the coordinator.
            # Additional nodes are hypervisors for CloudStack workloads,
            # not targets for infrastructure VM migration.
            log("Standalone mode: all CloudStack VMs stay on coordinator node")
            # Use the coordinator's actual IP from config rather than
            # assuming the lowest sorted IP is the coordinator.
            coordinator_ip = str(config.get('host_ip', '')).split('/')[0]
            if not coordinator_ip or not any(
                n['ip'] == coordinator_ip for n in nodes
            ):
                # Fallback if host_ip is missing or not in the node list
                coordinator_ip = sorted(nodes, key=lambda x: x['ip'])[0]['ip']
            placement[coordinator_ip] = [
                'cloudstack-management-1',
                'cloudstack-mysql-1'
            ]
        
        return placement
    
    def plan_migrations(self, current: Dict[str, List[str]], 
                       optimal: Dict[str, List[str]]) -> List[dict]:
        """Plan migrations needed to reach optimal state.

        Non-MySQL VMs are matched by exact name.  MySQL VMs are handled
        dynamically: the placement specifies how many ``mysql`` slots
        each node needs, and this method picks which specific MySQL VMs
        to move based on their live Group Replication role.

        Preference order for MySQL migration candidates:
        1. Replicas (SECONDARY) — migrate directly.
        2. Primary — trigger GR failover first, then migrate.
        """
        migrations = []
        
        # --- Phase 1: plan non-MySQL migrations (exact name match) ---
        for target_node, target_vms in optimal.items():
            for vm in target_vms:
                if vm == 'mysql':
                    continue  # handled in phase 2
                
                # Find where VM currently is
                current_node = None
                for node, vms in current.items():
                    if vm in vms:
                        current_node = node
                        break
                
                if current_node and current_node != target_node:
                    migrations.append({
                        'vm': vm,
                        'from': current_node,
                        'to': target_node
                    })
                    log(f"Planning migration: {vm} from {current_node} to {target_node}")

        # --- Phase 2: plan MySQL migrations based on GR role ---
        # Count how many mysql slots each node needs
        mysql_slots_needed: Dict[str, int] = {}
        for node_ip, vms in optimal.items():
            mysql_slots_needed[node_ip] = vms.count('mysql')

        # Count how many mysql VMs each node currently has
        mysql_current: Dict[str, List[str]] = {}
        for node_ip, vms in current.items():
            mysql_current[node_ip] = [
                vm for vm in vms if 'cloudstack-mysql' in vm
            ]

        # Find nodes that have too many mysql VMs (donors)
        # and nodes that need more (receivers)
        donors = []   # (node_ip, excess_count)
        receivers = []  # (node_ip, deficit_count)
        for node_ip in set(list(mysql_slots_needed.keys()) + list(mysql_current.keys())):
            have = len(mysql_current.get(node_ip, []))
            need = mysql_slots_needed.get(node_ip, 0)
            if have > need:
                donors.append((node_ip, have - need))
            elif have < need:
                receivers.append((node_ip, need - have))

        # For each receiver, pick MySQL VMs from donors
        for recv_ip, deficit in receivers:
            for _ in range(deficit):
                migrated = False
                for donor_idx, (donor_ip, excess) in enumerate(donors):
                    if excess <= 0:
                        continue
                    
                    available = mysql_current.get(donor_ip, [])
                    if not available:
                        continue

                    # Sort candidates: replicas first, primary last
                    replicas = []
                    primary = None
                    for vm in available:
                        if self._is_mysql_gr_primary(vm, donor_ip):
                            primary = vm
                        else:
                            replicas.append(vm)

                    if replicas:
                        # Prefer replica
                        chosen = replicas[0]
                        log(f"Selected MySQL replica {chosen} for migration")
                    elif primary:
                        # Only primary available — failover first
                        chosen = primary
                        log(f"Only MySQL primary {chosen} available, "
                            f"will failover before migration")
                        self._failover_mysql_gr_primary(chosen, donor_ip)
                    else:
                        continue

                    migrations.append({
                        'vm': chosen,
                        'from': donor_ip,
                        'to': recv_ip,
                    })
                    log(f"Planning MySQL migration: {chosen} "
                        f"from {donor_ip} to {recv_ip}")

                    # Update bookkeeping
                    available.remove(chosen)
                    donors[donor_idx] = (donor_ip, excess - 1)
                    migrated = True
                    break

                if not migrated:
                    log(f"No MySQL VM available to fill slot on {recv_ip}")
        
        return migrations

    def _failover_mysql_gr_primary(self, vm_name: str,
                                   hypervisor_ip: str) -> bool:
        """Trigger a Group Replication primary switchover.

        Asks the current primary to hand leadership to another member
        so that *vm_name* becomes a secondary and can be safely
        migrated.  Returns True on success, False on error.
        """
        try:
            config = load_config()
            if not config:
                return False

            mysql_ips = config.get('ha_mysql_ips', [])
            parts = vm_name.rsplit('-', 1)
            if len(parts) != 2 or not parts[1].isdigit():
                return False
            idx = int(parts[1]) - 1
            if idx < 0 or idx >= len(mysql_ips):
                return False
            mysql_ip = mysql_ips[idx]

            mysql_creds = get_mysql_credentials('cloudstack-mysql')
            root_pw = mysql_creds.get('root_password', '')
            ssh_key = get_ssh_private_key_path()

            # Pick a different member to become the new primary
            other_ips = [ip for i, ip in enumerate(mysql_ips) if i != idx]
            if not other_ips:
                log(f"No other MySQL members to failover to for {vm_name}")
                return False

            # Get the server_uuid of the first other member
            uuid_query = "SELECT @@server_uuid"
            target_ip = other_ips[0]
            cmd = (f"mysql -h {target_ip} -u root -p'{root_pw}' "
                   f"-N -B -e \"{uuid_query}\"")
            result = self._run_ssh(hypervisor_ip, cmd, ssh_key,
                                   timeout=10, capture_output=True)
            if result.returncode != 0 or not result.stdout.strip():
                log(f"Failed to get server_uuid from {target_ip}: "
                    f"{result.stderr}")
                return False

            new_primary_uuid = result.stdout.strip()

            # Execute the switchover on the current primary
            switch_query = (
                "SELECT group_replication_set_as_primary("
                f"'{new_primary_uuid}')"
            )
            cmd = (f"mysql -h {mysql_ip} -u root -p'{root_pw}' "
                   f"-N -B -e \"{switch_query}\"")
            result = self._run_ssh(hypervisor_ip, cmd, ssh_key,
                                   timeout=30, capture_output=True)
            if result.returncode != 0:
                log(f"GR failover failed for {vm_name}: {result.stderr}")
                return False

            log(f"GR failover complete: {vm_name} is now secondary, "
                f"new primary is {target_ip} ({new_primary_uuid})")
            return True

        except Exception as e:
            log(f"Error during GR failover for {vm_name}: {e}")
            return False
    
    def _run_ssh(self, host: str, command: str, ssh_key: str,
                 timeout: int = 30, capture_output: bool = False):
        """Run a command on a remote host via SSH.

        Returns the CompletedProcess result.  Raises on timeout or other
        subprocess errors so callers can let MigrationContext handle rollback.
        """
        args = [
            'ssh', '-i', ssh_key,
            '-o', 'StrictHostKeyChecking=no',
            f'root@{host}',
            command,
        ]
        return subprocess.run(
            args,
            capture_output=capture_output,
            text=True if capture_output else None,
            timeout=timeout,
        )

    def _run_scp(self, source_host: str, source_path: str,
                 dest_host: str, dest_path: str, ssh_key: str,
                 timeout: int = 300, bandwidth_limit: int = 0):
        """Copy a file between remote hosts via SCP (executed from source).

        Args:
            bandwidth_limit: Maximum transfer rate in Kbit/s.  0 means
                unlimited.  A sensible default for large disk images is
                ~800000 (≈100 MB/s) to avoid saturating the link and
                starving heartbeat traffic.
        """
        limit_flag = f'-l {bandwidth_limit} ' if bandwidth_limit else ''
        scp_cmd = (
            f'scp {limit_flag}-i {ssh_key} -o StrictHostKeyChecking=no '
            f'{source_path} root@{dest_host}:{dest_path}'
        )
        return self._run_ssh(source_host, scp_cmd, ssh_key, timeout=timeout)

    def _is_vm_running(self, host: str, vm_name: str, ssh_key: str) -> bool:
        """Check whether *vm_name* is in the 'running' state on *host*."""
        result = self._run_ssh(
            host,
            f'virsh domstate {vm_name}',
            ssh_key,
            capture_output=True,
        )
        return result.returncode == 0 and 'running' in result.stdout.strip()

    def _verify_disk_copy(self, source: str, dest: str,
                          disk_path: str, ssh_key: str) -> bool:
        """Verify a copied disk image matches the source.

        Compares file size first (fast), then md5sum (thorough).
        Returns True if both checks pass, False otherwise.
        """
        try:
            # Quick check: file size
            src_stat = self._run_ssh(
                source, f'stat -c %s {disk_path}', ssh_key,
                timeout=10, capture_output=True,
            )
            dst_stat = self._run_ssh(
                dest, f'stat -c %s {disk_path}', ssh_key,
                timeout=10, capture_output=True,
            )
            if src_stat.returncode != 0 or dst_stat.returncode != 0:
                log(f"Disk verify: could not stat files")
                return False

            src_size = src_stat.stdout.strip()
            dst_size = dst_stat.stdout.strip()
            if src_size != dst_size:
                log(f"Disk verify: size mismatch "
                    f"(source={src_size}, dest={dst_size})")
                return False

            log(f"Disk verify: size OK ({src_size} bytes)")

            # Thorough check: md5sum
            src_md5 = self._run_ssh(
                source, f'md5sum {disk_path}', ssh_key,
                timeout=600, capture_output=True,
            )
            dst_md5 = self._run_ssh(
                dest, f'md5sum {disk_path}', ssh_key,
                timeout=600, capture_output=True,
            )
            if src_md5.returncode != 0 or dst_md5.returncode != 0:
                log(f"Disk verify: md5sum command failed")
                return False

            src_hash = src_md5.stdout.strip().split()[0]
            dst_hash = dst_md5.stdout.strip().split()[0]
            if src_hash != dst_hash:
                log(f"Disk verify: checksum mismatch "
                    f"(source={src_hash}, dest={dst_hash})")
                return False

            log(f"Disk verify: checksum OK ({src_hash})")
            return True

        except Exception as e:
            log(f"Disk verify error: {e}")
            return False


    def _is_mysql_gr_primary(self, vm_name: str, hypervisor_ip: str) -> bool:
        """Check if a MySQL VM is the Group Replication primary.

        Queries the MySQL instance inside the VM via the hypervisor host.
        Returns True if the VM is the GR primary, False otherwise
        (including on any error — safe default to allow migration).
        """
        try:
            config = load_config()
            if not config or not config.get('ha_mode'):
                return False

            # Resolve the MySQL VM's IP from config
            mysql_ips = config.get('ha_mysql_ips', [])
            # Extract index from vm_name like 'cloudstack-mysql-2' → 2
            parts = vm_name.rsplit('-', 1)
            if len(parts) == 2 and parts[1].isdigit():
                idx = int(parts[1]) - 1
                if 0 <= idx < len(mysql_ips):
                    mysql_ip = mysql_ips[idx]
                else:
                    return False
            else:
                return False

            mysql_creds = get_mysql_credentials('cloudstack-mysql')
            root_pw = mysql_creds.get('root_password', '')

            ssh_key = get_ssh_private_key_path()
            query = (
                "SELECT MEMBER_ROLE FROM "
                "performance_schema.replication_group_members "
                f"WHERE MEMBER_HOST='{mysql_ip}'"
            )
            # Run mysql client from the hypervisor host, connecting to
            # the MySQL VM over the network (-h).  We cannot SSH into
            # the guest VM directly — only hypervisor-to-hypervisor SSH
            # keys are distributed.
            cmd = f"mysql -h {mysql_ip} -u root -p'{root_pw}' -N -B -e \"{query}\""
            result = self._run_ssh(hypervisor_ip, cmd, ssh_key,
                                   timeout=10, capture_output=True)

            if result.returncode == 0:
                role = result.stdout.strip().upper()
                is_primary = role == 'PRIMARY'
                log(f"MySQL VM {vm_name} ({mysql_ip}) GR role: {role}")
                return is_primary

            log(f"Could not determine GR role for {vm_name}: {result.stderr}")
            return False

        except Exception as e:
            log(f"Error checking GR primary status for {vm_name}: {e}")
            return False

    def migrate_vm(self, vm_name: str, source: str, dest: str) -> bool:
        """Migrate VM from source to dest node.

        Uses MigrationContext to record each completed step so that any
        subsequent failure triggers an automatic rollback in reverse order.
        """
        # Safety: never proceed with an empty or non-cloudstack VM name
        if not vm_name or 'cloudstack' not in vm_name.lower():
            log(f"Refusing to migrate invalid VM name: {vm_name!r}")
            return False

        log(f"Migrating {vm_name} from {source} to {dest}")
        ctx = MigrationContext(vm_name, source, dest)

        try:
            ssh_key = get_ssh_private_key_path()

            # --- Step 1: Shutdown VM on source ---
            log(f"Shutting down {vm_name} on {source}")
            result = self._run_ssh(source, f'virsh shutdown {vm_name}', ssh_key,
                                   capture_output=True)
            if result.returncode != 0:
                log(f"Failed to shutdown {vm_name} on {source}: {result.stderr}")
                ctx.rollback()
                return False

            import time
            # Wait for VM to fully reach 'shut off' state (up to 60s)
            shutdown_timeout = 60
            poll_interval = 5
            elapsed = 0
            while elapsed < shutdown_timeout:
                time.sleep(poll_interval)
                elapsed += poll_interval
                state_result = self._run_ssh(
                    source, f'virsh domstate {vm_name}', ssh_key,
                    capture_output=True,
                )
                if state_result.returncode == 0:
                    state = state_result.stdout.strip().lower()
                    if state == 'shut off':
                        log(f"{vm_name} is shut off after {elapsed}s")
                        break
                    log(f"{vm_name} state: {state} ({elapsed}s elapsed)")
                else:
                    break  # VM may already be gone

            # Force destroy if still not shut off
            if elapsed >= shutdown_timeout:
                log(f"{vm_name} did not shut off in {shutdown_timeout}s, force destroying")
                self._run_ssh(source, f'virsh destroy {vm_name}', ssh_key)
                time.sleep(3)

            # Record shutdown with rollback: restart VM on source
            ctx.record(MigrationStep(
                'shutdown_source',
                lambda: self._run_ssh(source, f'virsh start {vm_name}', ssh_key),
            ))
            log(f"Recorded step 'shutdown_source' for {vm_name}")

            # --- Step 2: Get VM XML ---
            log(f"Getting VM definition from {source}")
            result = self._run_ssh(
                source, f'virsh dumpxml {vm_name}', ssh_key, capture_output=True,
            )
            if result.returncode != 0:
                log(f"Error getting VM XML: {result.stderr}")
                ctx.rollback()
                return False

            vm_xml = result.stdout

            # --- Step 3: Copy disk image ---
            # Limit bandwidth to ~100 MB/s (800000 Kbit/s) so the transfer
            # does not saturate the network and starve heartbeat traffic.
            disk_path = os.path.join(get_vm_base_path(), f'{vm_name}.qcow2')
            shared_storage = os.path.ismount(SYSTEM_RESERVED_MOUNT) and \
                disk_path.startswith(SYSTEM_RESERVED_MOUNT)

            if shared_storage:
                log(f"Disk {disk_path} is on shared storage, skipping copy")
            else:
                log(f"Copying disk image from {source} to {dest}")
                result = self._run_scp(source, disk_path, dest, disk_path, ssh_key,
                                       bandwidth_limit=800000)
                if result.returncode != 0:
                    log(f"Failed to copy disk image for {vm_name}")
                    ctx.rollback()
                    return False

                # Verify disk integrity after copy
                if not self._verify_disk_copy(source, dest, disk_path, ssh_key):
                    log(f"Disk verification failed for {vm_name}, aborting migration")
                    self._run_ssh(dest, f'rm -f {disk_path}', ssh_key)
                    ctx.rollback()
                    return False

                # Record copy_disk with rollback: remove disk from destination
                ctx.record(MigrationStep(
                    'copy_disk',
                    lambda: self._run_ssh(dest, f'rm -f {disk_path}', ssh_key),
                ))
                log(f"Recorded step 'copy_disk' for {vm_name}")

            # --- Step 4: Copy cloud-init ISO (best-effort, not recorded) ---
            cloudinit_path = os.path.join(get_vm_base_path(), f'{vm_name}-cloudinit.iso')
            if not shared_storage:
                self._run_scp(source, cloudinit_path, dest, cloudinit_path, ssh_key, timeout=60)

            # --- Step 5: Define VM on destination ---
            # Write XML to a temp file on the destination instead of piping
            # through echo — the XML contains single quotes that break shell
            # quoting (e.g. type='kvm').
            log(f"Defining {vm_name} on {dest}")
            xml_remote_path = f'/tmp/{vm_name}.xml'
            # Use base64 to transfer the XML safely without quote issues
            xml_b64 = base64.b64encode(vm_xml.encode()).decode()
            result = self._run_ssh(
                dest,
                f"echo '{xml_b64}' | base64 -d > {xml_remote_path} && virsh define {xml_remote_path}; rc=$?; rm -f {xml_remote_path}; exit $rc",
                ssh_key,
                capture_output=True,
            )
            if result.returncode != 0:
                log(f"Failed to define {vm_name} on {dest}: {result.stderr}")
                ctx.rollback()
                return False

            # Record define_dest with rollback: undefine on destination
            ctx.record(MigrationStep(
                'define_dest',
                lambda: self._run_ssh(dest, f'virsh undefine {vm_name}', ssh_key),
            ))
            log(f"Recorded step 'define_dest' for {vm_name}")

            # --- Step 6: Start VM on destination ---
            log(f"Starting {vm_name} on {dest}")
            result = self._run_ssh(dest, f'virsh start {vm_name}', ssh_key,
                                   capture_output=True)
            if result.returncode != 0:
                log(f"Failed to start {vm_name} on {dest}: {result.stderr}")
                ctx.rollback()
                return False

            log(f"Recorded step 'start_dest' for {vm_name}")

            # --- Step 7: Confirm VM is running, then undefine on source ---
            if not self._is_vm_running(dest, vm_name, ssh_key):
                log(f"{vm_name} is not running on {dest} after start")
                ctx.rollback()
                return False

            # Enable autostart on destination so the VM survives host reboots
            self._run_ssh(dest, f'virsh autostart {vm_name}', ssh_key)
            log(f"Confirmed {vm_name} is running on {dest}, removing from {source}")
            self._run_ssh(source, f'virsh undefine {vm_name}', ssh_key)

            # --- Step 8: Send gratuitous ARP to update network switches ---
            # After migration the VM's MAC is now behind a different physical
            # port.  Switches and routers still have the old ARP entry pointing
            # to the source host, causing SSH timeouts until the cache expires.
            # Sending a gratuitous ARP from the VM forces an immediate update.
            import time
            time.sleep(5)  # Give the VM a moment to bring up networking
            result = self._run_ssh(
                dest,
                f"virsh domifaddr {vm_name} --source agent 2>/dev/null || virsh domifaddr {vm_name} 2>/dev/null",
                ssh_key,
                capture_output=True,
                timeout=15,
            )
            if result.returncode == 0 and result.stdout.strip():
                for line in result.stdout.strip().splitlines():
                    parts = line.split()
                    # Format: "iface  mac  protocol  address/prefix"
                    if '/' in (parts[-1] if parts else ''):
                        vm_ip = parts[-1].split('/')[0]
                        iface = parts[0] if parts[0] not in ('-', '') else 'eth0'
                        log(f"Sending gratuitous ARP for {vm_name} ({vm_ip})")
                        self._run_ssh(
                            dest,
                            f"virsh qemu-agent-command {vm_name} "
                            f"'{{\"execute\":\"guest-exec\",\"arguments\":{{\"path\":\"arping\","
                            f"\"arg\":[\"-c\",\"4\",\"-U\",\"-I\",\"{iface}\",\"{vm_ip}\"],"
                            f"\"capture-output\":true}}}}' 2>/dev/null || true",
                            ssh_key,
                            timeout=10,
                        )
            else:
                log(f"Could not get IP for {vm_name}, skipping gratuitous ARP")

            # Update placement registry so the health monitor and cluster
            # API reflect the new location.
            if self.vm_placement_registry is not None:
                # Derive role from VM name (cloudstack-management-1 → management)
                parts = vm_name.replace('cloudstack-', '').rsplit('-', 1)
                vm_role = parts[0] if parts else 'unknown'
                self.vm_placement_registry.record_placement(vm_name, vm_role, dest)

            log(f"Migration complete: {vm_name} -> {dest}")
            return True

        except Exception as e:
            log(f"Error migrating {vm_name}: {e}")
            ctx.rollback()
            return False
    
    def rebalance_on_node_add(self, new_node: dict, all_nodes: list = None):
        """Rebalance VMs when new node is added.

        Waits for the new node to finish its join-mode provisioning
        (transition to active) before migrating any VMs to it.

        Args:
            new_node: dict with at least 'ip' key for the newly added node.
            all_nodes: list of node dicts (each with 'ip' key). If None,
                falls back to local-only (single node).
        """
        log(f"Rebalancing VMs for new node: {new_node['ip']}")
        
        try:
            # Load config
            config = load_config()
            if not config:
                log("No configuration found, skipping rebalance")
                return
            
            if not all_nodes:
                log("No node list provided, skipping rebalance")
                return

            # Wait for the new node to be ready before migrating VMs to it.
            # A freshly joined node goes through provisioning steps (hypervisor
            # agent, ceph join, storage mount) before transitioning to active.
            # Migrating VMs before that completes will fail.
            import time
            new_ip = new_node['ip']
            ssh_key = get_ssh_private_key_path()
            max_wait = 600  # 10 minutes
            poll_interval = 15
            elapsed = 0

            log(f"Waiting for {new_ip} to reach active mode (up to {max_wait}s)...")
            while elapsed < max_wait:
                result = self._run_ssh(
                    new_ip,
                    "python3 -c \"import yaml; c=yaml.safe_load(open('/etc/cloudstack/config.yaml')); print(c.get('mode',''))\"",
                    ssh_key,
                    timeout=10,
                    capture_output=True,
                )
                if result.returncode == 0 and result.stdout.strip() == 'active':
                    log(f"Node {new_ip} is active after {elapsed}s")
                    break
                time.sleep(poll_interval)
                elapsed += poll_interval
            else:
                log(f"Node {new_ip} did not reach active mode within {max_wait}s, skipping rebalance")
                return

            log(f"Total nodes in cluster: {len(all_nodes)}")
            
            # Calculate optimal placement
            optimal = self.calculate_optimal_placement(all_nodes, config)
            
            # Get current placement
            current = self.get_vm_distribution(all_nodes)
            
            log(f"Current distribution: {current}")
            log(f"Optimal distribution: {optimal}")
            
            # Determine migrations needed
            migrations = self.plan_migrations(current, optimal)
            
            if not migrations:
                log("No migrations needed")
                return
            
            log(f"Executing {len(migrations)} migrations")
            
            # Execute migrations
            for migration in migrations:
                success = self.migrate_vm(
                    vm_name=migration['vm'],
                    source=migration['from'],
                    dest=migration['to']
                )
                
                if success:
                    log(f"Successfully migrated {migration['vm']}")
                else:
                    log(f"Failed to migrate {migration['vm']}")
            
            log("Rebalancing complete")
            
        except Exception as e:
            log(f"Error during rebalancing: {e}")
    
    def handle_node_failure(self, failed_node: dict, all_nodes: list = None):
        """Handle node failure - restart VMs on other nodes.

        Args:
            failed_node: dict with at least 'ip' key for the failed node.
            all_nodes: list of node dicts (each with 'ip' key). If None,
                falls back to empty.
        """
        log(f"Handling failure of node: {failed_node['ip']}")
        
        try:
            # Get VMs that were on failed node
            vms_on_failed = self.get_vms_on_node(failed_node['ip'])
            cloudstack_vms = [vm for vm in vms_on_failed if 'cloudstack' in vm.lower()]
            
            if not cloudstack_vms:
                log("No CloudStack VMs on failed node")
                return
            
            log(f"VMs to recover: {cloudstack_vms}")
            
            # Get available nodes (exclude failed node)
            available_nodes = [n for n in (all_nodes or [])
                              if n['ip'] != failed_node['ip']]
            
            if not available_nodes:
                log("No available nodes for failover!")
                return
            
            # Select node with most resources
            target_node = max(available_nodes, 
                            key=lambda n: n.get('resources', {}).get('memory_available', 0))
            
            log(f"Failover target: {target_node['ip']}")
            
            # Note: In real scenario, VMs on failed node are lost
            # This would require shared storage for true HA
            log("WARNING: VMs on failed node cannot be recovered without shared storage")
            log("Consider implementing shared storage (NFS/Ceph) for true HA")
            
        except Exception as e:
            log(f"Error handling node failure: {e}")
