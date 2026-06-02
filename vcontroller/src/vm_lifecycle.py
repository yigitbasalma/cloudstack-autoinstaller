"""
VM lifecycle management: provisioning and Ansible configuration.

Extracted from VController.provision_vms, provision_management_server,
provision_mysql_server, and configure_vms_with_ansible (Requirement 1.2).
"""

import logging
import os
import subprocess
import time

from .config import (
    log, save_state,
    VM_MEMORY_MANAGEMENT_LOW, VM_MEMORY_MANAGEMENT_HIGH,
    VM_MEMORY_MYSQL_LOW, VM_MEMORY_MYSQL_HIGH,
    VM_MEMORY_THRESHOLD_LOW, VM_MEMORY_THRESHOLD_HIGH,
    VM_CPU_MANAGEMENT_MIN, VM_CPU_MYSQL_MIN,
    VM_CPU_THRESHOLD_LOW, VM_CPU_THRESHOLD_HIGH,
    ANSIBLE_RETRY_COUNT, ANSIBLE_RETRY_DELAY,
)
from .config import resolve_mysql_ip
from .provisioner import VMProvisioner, VMProvisionerError
from .vm_manager import create_and_start_vm, get_vm_name
from .ansible_manager import AnsibleManager


class VMLifecycle:
    """Orchestrate VM provisioning, resource allocation, and Ansible configuration.

    Accepts ``VMProvisioner`` and ``AnsibleManager`` as constructor
    dependencies so the class can be tested and composed independently
    of the monolithic ``VController``.
    """

    def __init__(self, provisioner: VMProvisioner, ansible_manager: AnsibleManager, vm_placement_registry=None):
        self.provisioner = provisioner
        self.ansible_manager = ansible_manager
        self.vm_placement_registry = vm_placement_registry

    def provision_vms(self, config: dict, state: dict):
        """Orchestrate VM provisioning with proper error handling.

        Extracted from ``VController.provision_vms``.
        """
        logging.info("Starting VM provisioning...")

        try:
            # Reconcile state with libvirt — if VMs already exist in libvirt
            # but are missing from the state file (e.g. state was reset, or
            # process crashed after VM creation but before save_state), mark
            # them as created so we don't recreate them.
            try:
                self.provisioner.ensure_connection()
                conn = self.provisioner.conn
                from .vm_manager import get_vm_status

                if config.get('ha_mode'):
                    for i in range(1, 4):
                        vm_name = get_vm_name('management', i)
                        if not state.get(f'management_vm_{i}_created'):
                            status = get_vm_status(conn, vm_name)
                            if status.get('exists'):
                                logging.info(f"VM {vm_name} exists in libvirt but not in state — reconciling")
                                state[f'management_vm_{i}_created'] = True
                                save_state(state)
                        else:
                            # State says created, but verify it actually exists
                            status = get_vm_status(conn, vm_name)
                            if not status.get('exists'):
                                logging.warning(f"VM {vm_name} marked as created in state but not found in libvirt — clearing flag")
                                state[f'management_vm_{i}_created'] = False
                                save_state(state)
                else:
                    vm_name = get_vm_name('management', 1)
                    if not state.get('management_vm_1_created'):
                        status = get_vm_status(conn, vm_name)
                        if status.get('exists'):
                            logging.info(f"VM {vm_name} exists in libvirt but not in state — reconciling")
                            state['management_vm_1_created'] = True
                            save_state(state)
                    else:
                        status = get_vm_status(conn, vm_name)
                        if not status.get('exists'):
                            logging.warning(f"VM {vm_name} marked as created in state but not found in libvirt — clearing flag")
                            state['management_vm_1_created'] = False
                            save_state(state)

                if config.get('db_mode', 'auto') == 'auto':
                    vm_name = get_vm_name('mysql', 1)
                    if not state.get('mysql_vm_1_created'):
                        status = get_vm_status(conn, vm_name)
                        if status.get('exists'):
                            logging.info(f"VM {vm_name} exists in libvirt but not in state — reconciling")
                            state['mysql_vm_1_created'] = True
                            save_state(state)
                    else:
                        status = get_vm_status(conn, vm_name)
                        if not status.get('exists'):
                            logging.warning(f"VM {vm_name} marked as created in state but not found in libvirt — clearing flag")
                            state['mysql_vm_1_created'] = False
                            save_state(state)
            except Exception as e:
                logging.warning(f"State reconciliation with libvirt failed: {e}")

            # Download base image with checksum verification
            if not self.provisioner.download_base_image(config):
                raise VMProvisionerError("Failed to download base image")

            # Determine number of management servers
            if config.get('ha_mode'):
                # HA Mode - 3 management servers
                for i in range(1, 4):
                    vm_name = get_vm_name('management', i)
                    if not state.get(f'management_vm_{i}_created'):
                        logging.info(f"Provisioning Management Server {i}...")
                        if self.provision_management_server(config, vm_name, i):
                            state[f'management_vm_{i}_created'] = True
                            save_state(state)
                            if self.vm_placement_registry is not None:
                                host_ip = str(config.get('host_ip', '')).split('/')[0]
                                self.vm_placement_registry.record_placement(vm_name, "management", host_ip)
            else:
                # Standalone - single management server
                if not state.get('management_vm_1_created'):
                    logging.info("Provisioning Management Server VM...")
                    vm_name = get_vm_name('management', 1)
                    if self.provision_management_server(config, vm_name, 1):
                        state['management_vm_1_created'] = True
                        save_state(state)
                        if self.vm_placement_registry is not None:
                            host_ip = str(config.get('host_ip', '')).split('/')[0]
                            self.vm_placement_registry.record_placement(vm_name, "management", host_ip)

            # Provision MySQL Server (if auto mode)
            db_mode = config.get('db_mode', 'auto')
            if db_mode == 'auto':
                if not state.get('mysql_vm_1_created'):
                    logging.info("Provisioning MySQL Server VM...")
                    if self.provision_mysql_server(config):
                        state['mysql_vm_1_created'] = True
                        save_state(state)
                        if self.vm_placement_registry is not None:
                            host_ip = str(config.get('host_ip', '')).split('/')[0]
                            vm_name = get_vm_name('mysql', 1)
                            self.vm_placement_registry.record_placement(vm_name, "mysql", host_ip)
            else:
                db_host = config.get('db_host', '')
                logging.info(f"Using external database: {db_host}")
                state['mysql_vm_1_created'] = True  # Skip MySQL VM creation
                save_state(state)

            # Check if all VMs are created
            all_created = state.get('mysql_vm_1_created', False)
            if config.get('ha_mode'):
                all_created = all_created and all([
                    state.get(f'management_vm_{i}_created', False) for i in range(1, 4)
                ])
            else:
                all_created = all_created and state.get('management_vm_1_created', False)

            # Verify VMs are actually running in libvirt before proceeding
            if all_created:
                try:
                    self.provisioner.ensure_connection()
                    conn = self.provisioner.conn
                    vms_to_check = []
                    if config.get('ha_mode'):
                        for i in range(1, 4):
                            vms_to_check.append(get_vm_name('management', i))
                    else:
                        vms_to_check.append(get_vm_name('management', 1))
                    if config.get('db_mode', 'auto') == 'auto':
                        vms_to_check.append(get_vm_name('mysql', 1))

                    from .vm_manager import get_vm_status
                    for vm_name in vms_to_check:
                        status = get_vm_status(conn, vm_name)
                        if not status.get('active'):
                            logging.warning(
                                f"VM {vm_name} is in state '{status.get('state')}' — "
                                f"not active. Marking all_created=False to retry."
                            )
                            all_created = False
                            break
                except Exception as e:
                    logging.error(f"Error verifying VM status: {e}")
                    all_created = False

            # Wait for VMs to be ready and run Ansible
            if all_created and not state.get('ansible_configured'):
                self.configure_vms_with_ansible(config, state)

        except VMProvisionerError as e:
            logging.error(f"Provisioning error: {e}")
            raise
        except Exception as e:
            logging.error(f"Unexpected error during provisioning: {e}", exc_info=True)
            raise

    def provision_management_server(self, config: dict, vm_name: str, index: int = 0) -> bool:
        """Provision CloudStack management server VM.

        Extracted from ``VController.provision_management_server``.
        """
        try:
            # Ensure connection is healthy
            self.provisioner.ensure_connection()

            # Detect available resources and adjust VM allocation
            import psutil
            available_gb = psutil.virtual_memory().available // (1024**3)
            total_cpus = psutil.cpu_count()

            # Calculate memory allocation
            memory_mb = VM_MEMORY_MANAGEMENT_LOW if available_gb < VM_MEMORY_THRESHOLD_LOW else VM_MEMORY_MANAGEMENT_HIGH

            # Calculate CPU allocation (minimum 4, scale based on available CPUs)
            if total_cpus < VM_CPU_THRESHOLD_LOW:
                vcpus = max(VM_CPU_MANAGEMENT_MIN, total_cpus // 2)
            elif total_cpus < VM_CPU_THRESHOLD_HIGH:
                vcpus = max(VM_CPU_MANAGEMENT_MIN, total_cpus // 3)
            else:
                vcpus = max(VM_CPU_MANAGEMENT_MIN, total_cpus // 4)

            logging.info(f"Available resources: {available_gb}GB RAM, {total_cpus} CPUs")
            logging.info(f"Allocating to management VM: {memory_mb}MB RAM, {vcpus} vCPUs")

            # Determine bridges to use
            bridge = 'mgmtbr0'
            secondary_bridge = None

            # If storage is separate, add secondary interface on storagebr0
            if config.get('storage_separate'):
                secondary_bridge = 'storagebr0'
                logging.info(f"Management VM will use primary bridge: {bridge}, secondary bridge: {secondary_bridge}")
            else:
                logging.info(f"Management VM will use bridge: {bridge}")

            # Create VM disk
            disk_path = self.provisioner.create_vm_disk(vm_name, size_gb=50, config=config)

            # Create cloud-init ISO with proper IPs
            if config.get('ha_mode') and index > 0:
                # Override IPs for HA nodes
                config_copy = config.copy()
                config_copy['mgmt_ip'] = config['ha_mgmt_ips'][index - 1]
                # Add storage IP if separate storage network
                if config.get('storage_separate') and config.get('ha_storage_ips'):
                    config_copy['mgmt_storage_ip'] = config['ha_storage_ips'][index - 1]
                cloudinit_iso = self.provisioner.create_cloud_init_iso(vm_name, config_copy)
            else:
                cloudinit_iso = self.provisioner.create_cloud_init_iso(vm_name, config)

            # Create and start VM with specified bridge(s)
            success = create_and_start_vm(
                self.provisioner.conn,
                vm_name,
                disk_path,
                cloudinit_iso,
                memory_mb=memory_mb,
                vcpus=vcpus,
                bridge=bridge,
                secondary_bridge=secondary_bridge,
            )

            if success:
                logging.info(f"✓ Management server VM created: {vm_name}")
                return True
            else:
                logging.error("✗ Failed to create management server VM")
                return False

        except Exception as e:
            logging.error(f"Error provisioning management server: {e}", exc_info=True)
            return False

    def provision_mysql_server(self, config: dict) -> bool:
        """Provision MySQL database server VM.

        Extracted from ``VController.provision_mysql_server``.
        """
        vm_name = get_vm_name('mysql', 1)

        try:
            # Ensure connection is healthy
            self.provisioner.ensure_connection()

            # Detect available resources and adjust VM allocation
            import psutil
            available_gb = psutil.virtual_memory().available // (1024**3)
            total_cpus = psutil.cpu_count()

            # Calculate memory allocation
            memory_mb = VM_MEMORY_MYSQL_LOW if available_gb < VM_MEMORY_THRESHOLD_HIGH else VM_MEMORY_MYSQL_HIGH

            # Calculate CPU allocation (minimum 4, scale based on available CPUs)
            if total_cpus < VM_CPU_THRESHOLD_LOW:
                vcpus = max(VM_CPU_MYSQL_MIN, total_cpus // 2)
            elif total_cpus < VM_CPU_THRESHOLD_HIGH:
                vcpus = max(VM_CPU_MYSQL_MIN, total_cpus // 3)
            else:
                vcpus = max(VM_CPU_MYSQL_MIN, total_cpus // 4)

            logging.info(f"Available resources: {available_gb}GB RAM, {total_cpus} CPUs")
            logging.info(f"Allocating to MySQL VM: {memory_mb}MB RAM, {vcpus} vCPUs")

            # MySQL VMs always use management bridge (mgmtbr0)
            bridge = 'mgmtbr0'
            logging.info(f"MySQL VM will use bridge: {bridge}")

            # Create VM disk
            disk_path = self.provisioner.create_vm_disk(vm_name, size_gb=100, config=config)

            # Create cloud-init ISO
            cloudinit_iso = self.provisioner.create_cloud_init_iso(vm_name, config)

            # Create and start VM with specified bridge
            success = create_and_start_vm(
                self.provisioner.conn,
                vm_name,
                disk_path,
                cloudinit_iso,
                memory_mb=memory_mb,
                vcpus=vcpus,
                bridge=bridge,
            )

            if success:
                logging.info(f"✓ MySQL server VM created: {vm_name}")
                return True
            else:
                logging.error("✗ Failed to create MySQL server VM")
                return False

        except Exception as e:
            logging.error(f"Error provisioning MySQL server: {e}", exc_info=True)
            return False

    def configure_vms_with_ansible(self, config: dict, state: dict):
        """Configure VMs with Ansible, with proper readiness checks and retries.

        Extracted from ``VController.configure_vms_with_ansible``.
        """
        logging.info("Configuring VMs with Ansible...")

        try:
            # Generate Ansible inventory
            vm_ips = self.ansible_manager.get_vm_ips_from_config(config)
            self.ansible_manager.generate_inventory(config, vm_ips)

            # Remove stale SSH host keys for VMs that may have been
            # re-provisioned (e.g. after a failed attempt).  A new VM
            # gets a new host key; the old entry in known_hosts causes
            # "REMOTE HOST IDENTIFICATION HAS CHANGED" and Ansible
            # refuses to connect.
            known_hosts = "/var/lib/vcontroller/credentials/known_hosts"
            if os.path.exists(known_hosts):
                for vm_name, vm_ip in vm_ips.items():
                    try:
                        subprocess.run(
                            ["ssh-keygen", "-R", vm_ip, "-f", known_hosts],
                            capture_output=True,
                            text=True,
                            check=False,
                        )
                        logging.info(
                            "Removed stale host key for %s (%s)", vm_name, vm_ip,
                        )
                    except Exception:
                        logging.warning(
                            "Failed to remove host key for %s (%s)",
                            vm_name, vm_ip,
                            exc_info=True,
                        )

            # Wait for all VMs to be ready
            logging.info("Waiting for VMs to be ready...")
            all_ready = True

            for vm_name, vm_ip in vm_ips.items():
                logging.info(f"Checking readiness of {vm_name} ({vm_ip})...")
                if not self.provisioner.wait_for_vm_ready(vm_ip):
                    logging.error(f"VM {vm_name} did not become ready")
                    all_ready = False

            if not all_ready:
                raise VMProvisionerError("Not all VMs became ready")

            logging.info("✓ All VMs are ready")

            # Run Ansible playbooks with retries
            mysql_configured = False
            for attempt in range(1, ANSIBLE_RETRY_COUNT + 1):
                logging.info(f"Configuring MySQL (attempt {attempt}/{ANSIBLE_RETRY_COUNT})...")
                if self.ansible_manager.configure_mysql(config):
                    logging.info("✓ MySQL configured successfully")
                    mysql_configured = True
                    break
                else:
                    if attempt < ANSIBLE_RETRY_COUNT:
                        logging.warning(f"MySQL configuration failed, retrying in {ANSIBLE_RETRY_DELAY}s...")
                        time.sleep(ANSIBLE_RETRY_DELAY)

            if not mysql_configured:
                raise VMProvisionerError("Failed to configure MySQL after retries")

            # Configure management servers
            mgmt_configured = False
            for attempt in range(1, ANSIBLE_RETRY_COUNT + 1):
                logging.info(f"Configuring management server(s) (attempt {attempt}/{ANSIBLE_RETRY_COUNT})...")
                if self.ansible_manager.configure_management_servers(config):
                    logging.info("✓ Management server(s) configured successfully")
                    mgmt_configured = True
                    break
                else:
                    if attempt < ANSIBLE_RETRY_COUNT:
                        logging.warning(f"Management configuration failed, retrying in {ANSIBLE_RETRY_DELAY}s...")
                        time.sleep(ANSIBLE_RETRY_DELAY)

            if not mgmt_configured:
                raise VMProvisionerError("Failed to configure management servers after retries")

            # Mark as configured
            state['ansible_configured'] = True
            state['provisioned'] = True
            save_state(state)

            logging.info("=" * 60)
            logging.info("✓ CloudStack infrastructure provisioned successfully!")
            logging.info("=" * 60)

            # Display credentials summary
            from .credentials import display_credentials_summary
            display_credentials_summary()

        except Exception as e:
            logging.error(f"Error configuring VMs with Ansible: {e}", exc_info=True)
            raise

    # ------------------------------------------------------------------
    # HA upgrade provisioning
    # ------------------------------------------------------------------

    def provision_haproxy_server(self, config: dict, vm_name: str, index: int) -> bool:
        """Provision an HAProxy/keepalived VM.

        Follows the same resource-detection and bridge pattern used by
        ``provision_management_server`` but with lighter resource needs.
        """
        try:
            self.provisioner.ensure_connection()

            import psutil
            available_gb = psutil.virtual_memory().available // (1024**3)
            total_cpus = psutil.cpu_count()

            # HAProxy is lightweight — use the lower management tier
            memory_mb = VM_MEMORY_MANAGEMENT_LOW if available_gb < VM_MEMORY_THRESHOLD_LOW else VM_MEMORY_MANAGEMENT_HIGH
            if total_cpus < VM_CPU_THRESHOLD_LOW:
                vcpus = max(VM_CPU_MANAGEMENT_MIN, total_cpus // 2)
            elif total_cpus < VM_CPU_THRESHOLD_HIGH:
                vcpus = max(VM_CPU_MANAGEMENT_MIN, total_cpus // 3)
            else:
                vcpus = max(VM_CPU_MANAGEMENT_MIN, total_cpus // 4)

            logging.info(f"Available resources: {available_gb}GB RAM, {total_cpus} CPUs")
            logging.info(f"Allocating to HAProxy VM: {memory_mb}MB RAM, {vcpus} vCPUs")

            bridge = 'mgmtbr0'
            logging.info(f"HAProxy VM will use bridge: {bridge}")

            disk_path = self.provisioner.create_vm_disk(vm_name, size_gb=20, config=config)

            # Build config copy with the correct HAProxy IP for cloud-init
            config_copy = config.copy()
            haproxy_ips = config.get('ha_haproxy_ips', [])
            if haproxy_ips and index > 0 and index <= len(haproxy_ips):
                config_copy['haproxy_ip'] = haproxy_ips[index - 1]

            cloudinit_iso = self.provisioner.create_cloud_init_iso(vm_name, config_copy)

            success = create_and_start_vm(
                self.provisioner.conn,
                vm_name,
                disk_path,
                cloudinit_iso,
                memory_mb=memory_mb,
                vcpus=vcpus,
                bridge=bridge,
            )

            if success:
                logging.info(f"✓ HAProxy VM created: {vm_name}")
                return True
            else:
                logging.error(f"✗ Failed to create HAProxy VM: {vm_name}")
                return False

        except Exception as e:
            logging.error(f"Error provisioning HAProxy server: {e}", exc_info=True)
            return False

    def provision_mysql_server_ha(self, config: dict, vm_name: str, index: int) -> bool:
        """Provision an HA MySQL server VM (node 2 or 3).

        Re-uses the same resource sizing as ``provision_mysql_server`` but
        accepts an explicit *vm_name* and *index* so the cloud-init layer
        picks the correct IP from ``ha_mysql_ips``.
        """
        try:
            self.provisioner.ensure_connection()

            import psutil
            available_gb = psutil.virtual_memory().available // (1024**3)
            total_cpus = psutil.cpu_count()

            memory_mb = VM_MEMORY_MYSQL_LOW if available_gb < VM_MEMORY_THRESHOLD_HIGH else VM_MEMORY_MYSQL_HIGH
            if total_cpus < VM_CPU_THRESHOLD_LOW:
                vcpus = max(VM_CPU_MYSQL_MIN, total_cpus // 2)
            elif total_cpus < VM_CPU_THRESHOLD_HIGH:
                vcpus = max(VM_CPU_MYSQL_MIN, total_cpus // 3)
            else:
                vcpus = max(VM_CPU_MYSQL_MIN, total_cpus // 4)

            logging.info(f"Available resources: {available_gb}GB RAM, {total_cpus} CPUs")
            logging.info(f"Allocating to MySQL HA VM: {memory_mb}MB RAM, {vcpus} vCPUs")

            bridge = 'mgmtbr0'
            logging.info(f"MySQL HA VM will use bridge: {bridge}")

            disk_path = self.provisioner.create_vm_disk(vm_name, size_gb=100, config=config)

            # Override mysql_ip for the correct HA node
            config_copy = config.copy()
            mysql_ips = config.get('ha_mysql_ips', [])
            if mysql_ips and index > 0 and index <= len(mysql_ips):
                config_copy['mysql_ip'] = mysql_ips[index - 1]

            cloudinit_iso = self.provisioner.create_cloud_init_iso(vm_name, config_copy)

            success = create_and_start_vm(
                self.provisioner.conn,
                vm_name,
                disk_path,
                cloudinit_iso,
                memory_mb=memory_mb,
                vcpus=vcpus,
                bridge=bridge,
            )

            if success:
                logging.info(f"✓ MySQL HA VM created: {vm_name}")
                return True
            else:
                logging.error(f"✗ Failed to create MySQL HA VM: {vm_name}")
                return False

        except Exception as e:
            logging.error(f"Error provisioning MySQL HA server: {e}", exc_info=True)
            return False

    def provision_ha_upgrade(self, config: dict, state: dict):
        """Provision additional VMs for standalone-to-HA conversion.

        Provisions:
        - Management servers 2 and 3
        - MySQL servers 2 and 3 (if db_mode == 'auto')
        - HAProxy nodes 1 and 2
        Then runs Ansible configuration for all new VMs.

        Requirements: 5.1, 5.2, 5.3, 7.4, 7.5
        """
        logging.info("Starting HA upgrade provisioning...")

        try:
            # Reconcile state with libvirt for all HA VMs
            try:
                self.provisioner.ensure_connection()
                conn = self.provisioner.conn
                from .vm_manager import get_vm_status

                for i in range(1, 4):
                    for role in ('management', 'mysql', 'haproxy'):
                        if role == 'haproxy' and i > 2:
                            continue
                        vm_name = get_vm_name(role, i)
                        state_key = f'{role}_vm_{i}_created'
                        if state.get(state_key):
                            status = get_vm_status(conn, vm_name)
                            if not status.get('exists'):
                                logging.warning(f"VM {vm_name} marked as created but not in libvirt — clearing flag")
                                state[state_key] = False
                                save_state(state)
            except Exception as e:
                logging.warning(f"HA state reconciliation with libvirt failed: {e}")

            # Ensure base image is available
            if not self.provisioner.download_base_image(config):
                raise VMProvisionerError("Failed to download base image")

            # --- Management servers 1, 2, and 3 ---
            for i in range(1, 4):
                state_key = f'management_vm_{i}_created'
                if not state.get(state_key):
                    vm_name = get_vm_name('management', i)
                    logging.info(f"Provisioning Management Server {i}...")
                    if self.provision_management_server(config, vm_name, i):
                        state[state_key] = True
                        save_state(state)
                        if self.vm_placement_registry is not None:
                            host_ip = str(config.get('host_ip', '')).split('/')[0]
                            self.vm_placement_registry.record_placement(vm_name, "management", host_ip)
                    else:
                        raise VMProvisionerError(
                            f"Failed to provision management server {i}"
                        )

            # --- MySQL servers 2 and 3 (Req 5.2, only if db_mode == 'auto') ---
            db_mode = config.get('db_mode', 'auto')
            if db_mode == 'auto':
                for i in range(1, 4):
                    state_key = f'mysql_vm_{i}_created'
                    if not state.get(state_key):
                        vm_name = get_vm_name('mysql', i)
                        logging.info(f"Provisioning MySQL Server {i}...")
                        if self.provision_mysql_server_ha(config, vm_name, i):
                            state[state_key] = True
                            save_state(state)
                            if self.vm_placement_registry is not None:
                                host_ip = str(config.get('host_ip', '')).split('/')[0]
                                self.vm_placement_registry.record_placement(vm_name, "mysql", host_ip)
                        else:
                            raise VMProvisionerError(
                                f"Failed to provision MySQL server {i}"
                            )

            # --- HAProxy nodes 1 and 2 (Req 5.3) ---
            for i in (1, 2):
                state_key = f'haproxy_vm_{i}_created'
                if not state.get(state_key):
                    vm_name = get_vm_name('haproxy', i)
                    logging.info(f"Provisioning HAProxy Node {i}...")
                    if self.provision_haproxy_server(config, vm_name, i):
                        state[state_key] = True
                        save_state(state)
                        if self.vm_placement_registry is not None:
                            host_ip = str(config.get('host_ip', '')).split('/')[0]
                            self.vm_placement_registry.record_placement(vm_name, "haproxy", host_ip)
                    else:
                        raise VMProvisionerError(
                            f"Failed to provision HAProxy node {i}"
                        )

            # --- Ansible configuration for all new VMs (Req 7.4, 7.5) ---
            if not state.get('ha_ansible_configured'):
                self._configure_ha_vms_with_ansible(config, state)

        except VMProvisionerError as e:
            logging.error(f"HA provisioning error: {e}")
            raise
        except Exception as e:
            logging.error(f"Unexpected error during HA provisioning: {e}", exc_info=True)
            raise

    def _configure_ha_vms_with_ansible(self, config: dict, state: dict):
        """Run Ansible playbooks for all newly provisioned HA VMs.

        Regenerates the inventory (now including HA nodes), waits for
        readiness, then configures MySQL, management, and HAProxy nodes
        with retries.
        """
        logging.info("Configuring HA VMs with Ansible...")

        try:
            # Regenerate inventory with all HA nodes
            vm_ips = self.ansible_manager.get_vm_ips_from_config(config)

            # Include HAProxy IPs in the VM IP map for readiness checks
            for idx, ip in enumerate(config.get('ha_haproxy_ips', []), 1):
                vm_ips[f'cloudstack-haproxy-{idx}'] = ip

            self.ansible_manager.generate_inventory(config, vm_ips)

            # Remove stale SSH host keys for all HA VMs.
            # During standalone→HA upgrade, existing VMs may have been
            # re-provisioned with new host keys.  Stale entries in
            # known_hosts cause "REMOTE HOST IDENTIFICATION HAS CHANGED"
            # and Ansible refuses to connect.
            known_hosts = "/var/lib/vcontroller/credentials/known_hosts"
            if os.path.exists(known_hosts):
                for vm_name, vm_ip in vm_ips.items():
                    try:
                        subprocess.run(
                            ["ssh-keygen", "-R", vm_ip, "-f", known_hosts],
                            capture_output=True,
                            text=True,
                            check=False,
                        )
                        logging.info(
                            "Removed stale host key for %s (%s)", vm_name, vm_ip,
                        )
                    except Exception:
                        logging.warning(
                            "Failed to remove host key for %s (%s)",
                            vm_name, vm_ip,
                            exc_info=True,
                        )

            # Wait for all new VMs to be ready
            logging.info("Waiting for HA VMs to be ready...")
            all_ready = True
            for vm_name, vm_ip in vm_ips.items():
                logging.info(f"Checking readiness of {vm_name} ({vm_ip})...")
                if not self.provisioner.wait_for_vm_ready(vm_ip):
                    logging.error(f"VM {vm_name} did not become ready")
                    all_ready = False

            if not all_ready:
                raise VMProvisionerError("Not all HA VMs became ready")

            logging.info("✓ All HA VMs are ready")

            # Configure MySQL servers (Req 7.5)
            db_mode = config.get('db_mode', 'auto')
            if db_mode == 'auto':
                mysql_configured = False
                for attempt in range(1, ANSIBLE_RETRY_COUNT + 1):
                    logging.info(f"Configuring MySQL HA nodes (attempt {attempt}/{ANSIBLE_RETRY_COUNT})...")
                    if self.ansible_manager.configure_mysql(config):
                        logging.info("✓ MySQL HA nodes configured successfully")
                        mysql_configured = True
                        break
                    else:
                        if attempt < ANSIBLE_RETRY_COUNT:
                            logging.warning(
                                f"MySQL HA configuration failed, retrying in {ANSIBLE_RETRY_DELAY}s..."
                            )
                            time.sleep(ANSIBLE_RETRY_DELAY)

                if not mysql_configured:
                    raise VMProvisionerError("Failed to configure MySQL HA nodes after retries")

            # Configure management servers (Req 7.4)
            mgmt_configured = False
            for attempt in range(1, ANSIBLE_RETRY_COUNT + 1):
                logging.info(f"Configuring management HA servers (attempt {attempt}/{ANSIBLE_RETRY_COUNT})...")
                if self.ansible_manager.configure_management_servers(config):
                    logging.info("✓ Management HA servers configured successfully")
                    mgmt_configured = True
                    break
                else:
                    if attempt < ANSIBLE_RETRY_COUNT:
                        logging.warning(
                            f"Management HA configuration failed, retrying in {ANSIBLE_RETRY_DELAY}s..."
                        )
                        time.sleep(ANSIBLE_RETRY_DELAY)

            if not mgmt_configured:
                raise VMProvisionerError("Failed to configure management HA servers after retries")

            # Configure HAProxy nodes (Req 7.2, 7.3)
            haproxy_configured = False
            for attempt in range(1, ANSIBLE_RETRY_COUNT + 1):
                logging.info(f"Configuring HAProxy nodes (attempt {attempt}/{ANSIBLE_RETRY_COUNT})...")
                if self.ansible_manager.run_playbook(
                    'haproxy-keepalived.yml',
                    extra_vars={
                        'ha_vip': config.get('ha_vip', ''),
                        'ha_mgmt_ips': config.get('ha_mgmt_ips', []),
                        'ha_mysql_ips': config.get('ha_mysql_ips', []),
                        'ha_haproxy_ips': config.get('ha_haproxy_ips', []),
                    },
                ):
                    logging.info("✓ HAProxy nodes configured successfully")
                    haproxy_configured = True
                    break
                else:
                    if attempt < ANSIBLE_RETRY_COUNT:
                        logging.warning(
                            f"HAProxy configuration failed, retrying in {ANSIBLE_RETRY_DELAY}s..."
                        )
                        time.sleep(ANSIBLE_RETRY_DELAY)

            if not haproxy_configured:
                raise VMProvisionerError("Failed to configure HAProxy nodes after retries")

            # Mark HA Ansible as configured
            state['ha_ansible_configured'] = True
            save_state(state)

            logging.info("=" * 60)
            logging.info("✓ HA upgrade provisioning and configuration complete!")
            logging.info("=" * 60)

        except Exception as e:
            logging.error(f"Error configuring HA VMs with Ansible: {e}", exc_info=True)
            raise
