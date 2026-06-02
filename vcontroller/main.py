#!/usr/bin/env python3
"""
VController - Main entry point
Monitors CloudStack config and provisions VMs

This module is a thin orchestrator that delegates to focused classes:
- NetworkSetup: network configuration via Ansible
- VMLifecycle: VM provisioning and Ansible configuration
- CephJoiner: Ceph cluster deployment and joining
- NodeEventHandler: node add/remove event processing
"""

import os
import sys
import time
import signal
import socket
import logging

from src.config import (
    log, LogLevel, setup_logging, load_config, save_config, load_state, save_state,
    setup_system_reserved_storage,
)
from src.watcher import start_watcher
from src.provisioner import VMProvisioner
from src.ansible_manager import AnsibleManager
from src.node_discovery import NodeDiscovery
from src.rebalancer import VMRebalancer
from src.ceph_manager import CephManager
from src.cluster_coordinator import ClusterCoordinator
from src.config import get_is_master
from src.cluster_api import ClusterAPI
from src.network_setup import NetworkSetup
from src.vm_lifecycle import VMLifecycle
from src.vm_placement_registry import VMPlacementRegistry
from src.ha_config_sync import HAConfigPoller
from src.ceph_joiner import CephJoiner
from src.node_event_handler import NodeEventHandler
from src.vm_health_monitor import VMHealthMonitor


class VController:
    """Main controller class"""
    
    def __init__(self):
        # Setup logging
        setup_logging(LogLevel.INFO)
        
        # Get local IP
        self.local_ip = self._get_local_ip()
        
        # Initialize core managers
        self.provisioner = VMProvisioner()
        self.ansible_manager = AnsibleManager()
        self.ceph_manager = CephManager()
        
        # Delegate classes (Requirement 1.5)
        self.network_setup = NetworkSetup(self.ansible_manager)
        self.vm_placement_registry = VMPlacementRegistry()
        self.rebalancer = VMRebalancer(vm_placement_registry=self.vm_placement_registry)
        self.vm_lifecycle = VMLifecycle(self.provisioner, self.ansible_manager, vm_placement_registry=self.vm_placement_registry)
        self.ceph_joiner = CephJoiner(self.ceph_manager)
        # NodeEventHandler initialized after cluster coordinator (needs coordinator ref)
        self.node_event_handler = None
        
        # HA config poller for follower nodes (started after coordinator init)
        self.ha_config_poller = None
        
        # VM health monitor (coordinator only, active mode)
        self.vm_health_monitor = None
        
        # Initialize cluster coordinator (will be set up after node discovery)
        self.cluster_coordinator = None
        
        # Node discovery kept for get_local_ip utility but UDP broadcast
        # is disabled. Node join/leave events are handled by TCP heartbeat.
        self.node_discovery = NodeDiscovery()
        
        self.observer = None
        self.running = True
        self.coordinator_initialized = False

        # Cluster API will be started once config.yaml is available
        self.cluster_api = None
    
    def _get_local_ip(self) -> str:
        """Get local IP address from config or network interface
        
        IMPORTANT: This should always return the management network IP (host_ip),
        NOT the storage network IP. The cluster coordinator must only listen on the management network.
        """
        try:
            # First try to get from config file
            config = load_config()
            if config and 'host_ip' in config:
                # Extract IP from CIDR notation (e.g., 192.168.1.20/24 -> 192.168.1.20)
                host_ip = config['host_ip'].split('/')[0]
                logging.info(f"Using management IP from config: {host_ip}")
                return host_ip
        except Exception as e:
            logging.warning(f"Could not get IP from config: {e}")
        
        # Fallback: detect from network
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(('8.8.8.8', 80))
            ip = s.getsockname()[0]
            s.close()
            logging.info(f"Detected local IP: {ip}")
            return ip
        except Exception as e:
            logging.error(f"Failed to detect local IP: {e}")
            return '127.0.0.1'
    
    def _init_cluster_coordinator(self):
        """Initialize cluster coordinator after discovering peers"""
        if self.coordinator_initialized:
            return
        
        # Wait a bit for node discovery to find peers
        logging.info("Waiting for node discovery...")
        time.sleep(5)
        
        # Read coordinator role from config
        config = load_config()
        is_master = get_is_master(config)
        
        # Determine coordinator IP
        if is_master:
            coordinator_ip = self.local_ip
        else:
            coordinator_ip = (config.get('coordinator_ip', '') or config.get('mgmt_server', '')) if config else ''
            if not coordinator_ip:
                logging.error("No coordinator_ip configured, cannot determine coordinator IP")
                return
        
        logging.info("=" * 60)
        logging.info("Initializing Cluster Coordinator")
        logging.info("=" * 60)
        logging.info(f"Local IP: {self.local_ip}")
        logging.info(f"Role: {'COORDINATOR' if is_master else 'FOLLOWER'}")
        logging.info(f"Coordinator IP: {coordinator_ip}")
        
        # Create cluster coordinator
        self.cluster_coordinator = ClusterCoordinator(
            local_ip=self.local_ip,
            is_master=is_master,
            coordinator_ip=coordinator_ip,
            on_follower_connected=self._on_heartbeat_follower_connected,
            on_follower_lost=self._on_heartbeat_follower_lost,
            on_role_changed=self._on_role_changed,
        )
        
        # Wait for coordinator to be ready
        if self.cluster_coordinator.wait_for_ready(timeout=30):
            logging.info("✓ Cluster coordinator ready")
        else:
            logging.warning("⚠ Cluster coordinator not ready, continuing anyway...")
        
        # Register self in membership
        self.cluster_coordinator.add_vcontroller_node(self.local_ip)
        self.coordinator_initialized = True
        
        # Initialize NodeEventHandler now that cluster coordinator is ready
        self.node_event_handler = NodeEventHandler(
            self.ceph_manager, self.rebalancer, self.cluster_coordinator
        )
        
        # Start HA config poller on follower nodes (Requirement 10.1)
        if not is_master:
            self.ha_config_poller = HAConfigPoller(
                coordinator_ip=coordinator_ip,
                on_config_changed=self.deploy_local_hypervisor_agent,
            )
            self.ha_config_poller.start()
            logging.info("HAConfigPoller started for follower node")

        # UDP discovery components removed — TCP heartbeat is the single
        # source of node join/leave events.
        if is_master:
            # Start VM health monitor if cluster is already in active mode (Req 6.1)
            # Only start after HA provisioning is complete to avoid recovering
            # VMs that haven't been created yet.
            if config and config.get('mode') == 'active' and self.vm_health_monitor is None:
                state = load_state()
                if state.get('ha_ansible_configured') or not config.get('ha_mode'):
                    self.vm_health_monitor = VMHealthMonitor(
                        rebalancer=self.rebalancer,
                        vm_lifecycle=self.vm_lifecycle,
                        provisioner=self.provisioner,
                        cluster_coordinator=self.cluster_coordinator,
                        local_ip=self.local_ip,
                    )
                    self.vm_health_monitor.start()
                    logging.info("VMHealthMonitor started for coordinator node")
    
    def on_node_added(self, node_info: dict):
        """Callback when new node is detected — delegates to NodeEventHandler"""
        # Cluster coordinator must be initialized after network config.
        # If it hasn't been initialized yet, we can't process node events.
        if not self.coordinator_initialized:
            logging.info(
                "Node detected (%s) but cluster coordinator not yet initialized "
                "(waiting for network configuration). Event will be handled on next discovery cycle.",
                node_info.get('ip', 'unknown'),
            )
            return
        
        if self.node_event_handler:
            self.node_event_handler.on_node_added(node_info, self.local_ip)
        else:
            logging.warning("NodeEventHandler not initialized, cannot process node addition")
    
    def on_node_removed(self, node_info: dict):
        """Callback when node is removed — delegates to NodeEventHandler"""
        if self.node_event_handler:
            self.node_event_handler.on_node_removed(node_info, self.local_ip)
        else:
            logging.warning("NodeEventHandler not initialized, cannot process node removal")

    def _on_role_changed(self, is_now_coordinator: bool):
        """Called by ClusterCoordinator when this node's role changes.

        Coordinator (is_now_coordinator=True):
        - Start VMHealthMonitor (active mode)
        - Start ClusterAPI
        - Stop HAConfigPoller

        Follower (is_now_coordinator=False):
        - Stop VMHealthMonitor
        - Stop ClusterAPI
        - Start HAConfigPoller

        Requirements: 4.4, 4.5
        """
        if is_now_coordinator:
            logging.info("Role changed to COORDINATOR — adjusting services")

            # Stop HAConfigPoller (no longer a follower)
            if self.ha_config_poller is not None:
                self.ha_config_poller.stop()
                self.ha_config_poller = None
                logging.info("HAConfigPoller stopped (now coordinator)")

            # Start VMHealthMonitor if config mode is 'active' and not already running
            if self.vm_health_monitor is None:
                config = load_config()
                if config and config.get('mode') == 'active':
                    self.vm_health_monitor = VMHealthMonitor(
                        rebalancer=self.rebalancer,
                        vm_lifecycle=self.vm_lifecycle,
                        provisioner=self.provisioner,
                        cluster_coordinator=self.cluster_coordinator,
                        local_ip=self.local_ip,
                    )
                    self.vm_health_monitor.start()
                    logging.info("VMHealthMonitor started (new coordinator)")

            # Start ClusterAPI if not already running
            if self.cluster_api is None:
                self.cluster_api = ClusterAPI(
                    vm_placement_registry=self.vm_placement_registry,
                    cluster_coordinator=self.cluster_coordinator,
                )
                self.cluster_api.start()
                logging.info("ClusterAPI started (new coordinator)")

        else:
            logging.info("Role changed to FOLLOWER — adjusting services")

            # Stop VMHealthMonitor (only coordinator runs it)
            if self.vm_health_monitor is not None:
                self.vm_health_monitor.stop()
                self.vm_health_monitor = None
                logging.info("VMHealthMonitor stopped (now follower)")

            # Stop ClusterAPI (only coordinator runs it)
            if self.cluster_api is not None:
                self.cluster_api.stop()
                self.cluster_api = None
                logging.info("ClusterAPI stopped (now follower)")

            # Start HAConfigPoller if not already running
            if self.ha_config_poller is None:
                coordinator_ip = self.cluster_coordinator.get_coordinator_address()
                self.ha_config_poller = HAConfigPoller(
                    coordinator_ip=coordinator_ip,
                    on_config_changed=self.deploy_local_hypervisor_agent,
                )
                self.ha_config_poller.start()
                logging.info("HAConfigPoller started (now follower, coordinator=%s)", coordinator_ip)

    def _on_heartbeat_follower_connected(self, follower_ip: str):
        """Callback when a follower connects via TCP heartbeat.

        Bridges the heartbeat connection event into the same on_node_added
        pipeline used by UDP node discovery, so that VM rebalancing is
        triggered regardless of which mechanism detects the follower first.
        """
        logging.info(
            "Heartbeat follower connected: %s — triggering node-added event",
            follower_ip,
        )
        # Build a minimal node_info dict matching what NodeDiscovery provides
        node_info = {
            'ip': follower_ip,
            'hostname': 'unknown',
            'resources': {},
        }
        self.on_node_added(node_info)

    def _on_heartbeat_follower_lost(self, follower_ip: str):
        """Callback when a follower is lost via TCP heartbeat timeout.

        Bridges the heartbeat loss event into the on_node_removed pipeline
        so that VM failover and Ceph cleanup are triggered.
        """
        logging.info(
            "Heartbeat follower lost: %s — triggering node-removed event",
            follower_ip,
        )
        node_info = {
            'ip': follower_ip,
            'hostname': 'unknown',
        }
        self.on_node_removed(node_info)
    
    def handle_config_change(self):
        """Handle configuration file changes"""
        logging.info("Configuration changed, processing...")
        
        # Load configuration
        config = load_config()
        if not config:
            # Distinguish between missing file and empty/mid-write file
            if os.path.exists('/etc/cloudstack/config.yaml'):
                logging.debug("Config file exists but is empty or being written, skipping this event")
            else:
                logging.warning("No configuration file found")
            return
        
        # Load state
        state = load_state()
        
        # Backward compatibility: map role → mode
        mode = config.get('mode')
        is_master = get_is_master(config)
        if not mode:
            role = config.get('role', 'create')
            mode = 'create' if role == 'management' else 'join'
            logging.warning(f"Deprecated 'role' field found, mapping to mode={mode}")
        
        # Start Cluster API if applicable
        self._ensure_cluster_api(mode, is_master)
        
        # === COMMON STEPS (all nodes, all modes including active) ===
        
        # Step 1: Network configuration
        if not state.get('network_configured'):
            # Active mode means network was already configured in a previous
            # run but state file may have been lost — skip reconfiguration.
            if mode == 'active':
                logging.info("Mode is active, assuming network already configured")
                state['network_configured'] = True
                save_state(state)
            else:
                logging.info("=" * 60)
                logging.info("Configuring network interfaces...")
                logging.info("=" * 60)
                
                if self.network_setup.configure(config):
                    state['network_configured'] = True
                    save_state(state)
                    logging.info("✓ Network configuration completed successfully")
                else:
                    logging.error("✗ Failed to configure network")
                    logging.error("Cannot proceed without network configuration")
                    return
        else:
            logging.info("Network already configured")
        
        # Initialize cluster coordinator now that the management IP is
        # assigned to an interface and we can safely bind to it.
        if not self.coordinator_initialized:
            # Re-resolve local_ip from config — the IP is now live on the interface
            config_ip = config.get('host_ip', '').split('/')[0]
            if config_ip:
                self.local_ip = config_ip
                logging.info(f"Updated local IP to configured management IP: {self.local_ip}")
            self._init_cluster_coordinator()
        
        # Active mode — check for HA upgrade, otherwise just monitor
        if mode == 'active':
            # Ensure system_reserved mount on service restart.
            # After a host reboot the NFS server (or Ceph) may not be ready
            # immediately, so retry a few times before giving up.
            if config.get('storage_backend') in ('nfs', 'ceph'):
                if not os.path.ismount('/mnt/system_reserved'):
                    import time as _time
                    max_attempts = 12  # 12 × 15s = 3 minutes
                    for attempt in range(1, max_attempts + 1):
                        logging.info(
                            "Mounting system_reserved (attempt %d/%d)...",
                            attempt, max_attempts,
                        )
                        if setup_system_reserved_storage(config):
                            break
                        if attempt < max_attempts:
                            _time.sleep(15)
                    else:
                        logging.error(
                            "system_reserved mount failed after %d attempts, "
                            "VMs using shared storage may not start",
                            max_attempts,
                        )

            # Start VM health monitor if coordinator and not already running (Req 6.1)
            # Only start after HA provisioning is complete to avoid recovering
            # VMs that haven't been created yet.
            if is_master and self.coordinator_initialized and self.vm_health_monitor is None:
                if state.get('ha_ansible_configured') or not config.get('ha_mode'):
                    self.vm_health_monitor = VMHealthMonitor(
                        rebalancer=self.rebalancer,
                        vm_lifecycle=self.vm_lifecycle,
                        provisioner=self.provisioner,
                        cluster_coordinator=self.cluster_coordinator,
                        local_ip=self.local_ip,
                    )
                    self.vm_health_monitor.start()
                    logging.info("VMHealthMonitor started for coordinator node")

            # Detect standalone → HA transition: ha_mode is True but HA
            # VMs have not been provisioned yet. Only coordinator provisions.
            if is_master and config.get('ha_mode') and not state.get('ha_ansible_configured'):
                logging.info("=" * 60)
                logging.info("HA mode enabled — starting HA upgrade provisioning...")
                logging.info("=" * 60)

                # Acquire the failover lock so VMHealthMonitor skips health
                # checks while we are creating the HA VMs. Without this,
                # the monitor sees the HA placement plan, reports the
                # not-yet-created VMs as "missing", and tries to recover them.
                failover_lock = '/var/lib/vcontroller/failover.lock'
                try:
                    with open(failover_lock, 'w') as f:
                        f.write(str(os.getpid()))
                    self.vm_lifecycle.provision_ha_upgrade(config, state)
                    logging.info("✓ HA upgrade provisioning completed successfully")

                    # Start VMHealthMonitor now that HA VMs exist
                    if self.vm_health_monitor is None:
                        self.vm_health_monitor = VMHealthMonitor(
                            rebalancer=self.rebalancer,
                            vm_lifecycle=self.vm_lifecycle,
                            provisioner=self.provisioner,
                            cluster_coordinator=self.cluster_coordinator,
                            local_ip=self.local_ip,
                        )
                        self.vm_health_monitor.start()
                        logging.info("VMHealthMonitor started after HA upgrade provisioning")
                except Exception as e:
                    logging.error(f"HA upgrade provisioning failed: {e}", exc_info=True)
                finally:
                    try:
                        os.remove(failover_lock)
                    except OSError:
                        pass
            else:
                logging.info("Node is active, no provisioning needed")
            return
        
        # === CREATE MODE (coordinator only) ===
        if mode == 'create':
            if not is_master:
                logging.info("Follower node in create mode — skipping VM provisioning, waiting for coordinator")
                return

            # Step 2: Ceph bootstrap (create new cluster)
            if config.get('storage_backend') != 'nfs':
                if not state.get('ceph_deployed'):
                    logging.info("=" * 60)
                    logging.info("Deploying Ceph storage cluster...")
                    logging.info("=" * 60)
                    if self.ceph_joiner.deploy_ceph(config, self.ansible_manager):
                        state['ceph_deployed'] = True
                        save_state(state)
                        logging.info("✓ Ceph storage cluster deployed successfully")
                    else:
                        logging.warning("Ceph deployment failed or skipped, continuing with local storage")
                        config['storage_backend'] = 'local'
            else:
                logging.info("NFS storage backend selected, skipping Ceph deployment")
            
            # Step 2.5: Hypervisor agent
            if not state.get('hypervisor_agent_deployed'):
                logging.info("=" * 60)
                logging.info("Deploying hypervisor agent locally...")
                logging.info("=" * 60)
                
                if self.deploy_local_hypervisor_agent(config):
                    state['hypervisor_agent_deployed'] = True
                    save_state(state)
                    logging.info("✓ Hypervisor agent deployed successfully")
                else:
                    logging.error("✗ Failed to deploy hypervisor agent")
                    return
            else:
                logging.info("Hypervisor agent already deployed")

            # Step 3: Mount system_reserved shared storage for VM disks
            if not state.get('system_reserved_mounted'):
                logging.info("=" * 60)
                logging.info("Setting up system_reserved storage...")
                logging.info("=" * 60)
                if setup_system_reserved_storage(config):
                    state['system_reserved_mounted'] = True
                    save_state(state)
                    logging.info("✓ System reserved storage ready")
                elif config.get('storage_backend') in ('nfs', 'ceph'):
                    logging.error(
                        "✗ System reserved storage is required for "
                        f"'{config['storage_backend']}' backend but mount failed. "
                        "Cannot proceed with VM provisioning."
                    )
                    return
                else:
                    logging.warning("System reserved storage not available, using local disk")
            
            # Step 4: Provision VMs + Ansible config
            if not state.get('provisioned'):
                try:
                    self.vm_lifecycle.provision_vms(config, state)
                except Exception as e:
                    logging.error(f"Error during provisioning: {e}", exc_info=True)
            
            # All create steps done → transition to active
            if state.get('provisioned'):
                self._transition_to_active(config)
                # Start VMHealthMonitor now that HA VMs exist
                if self.vm_health_monitor is None:
                    self.vm_health_monitor = VMHealthMonitor(
                        rebalancer=self.rebalancer,
                        vm_lifecycle=self.vm_lifecycle,
                        provisioner=self.provisioner,
                        cluster_coordinator=self.cluster_coordinator,
                        local_ip=self.local_ip,
                    )
                    self.vm_health_monitor.start()
                    logging.info("VMHealthMonitor started after initial provisioning")
        
        # === JOIN MODE ===
        elif mode == 'join':
            # Step 2: Hypervisor agent
            if not state.get('hypervisor_agent_deployed'):
                logging.info("=" * 60)
                logging.info("Deploying hypervisor agent locally...")
                logging.info("=" * 60)
                
                if self.deploy_local_hypervisor_agent(config):
                    state['hypervisor_agent_deployed'] = True
                    save_state(state)
                    logging.info("✓ Hypervisor agent deployed successfully")
                else:
                    logging.error("✗ Failed to deploy hypervisor agent")
                    return
            else:
                logging.info("Hypervisor agent already deployed")

            # Step 3: Join existing Ceph cluster (add OSDs)
            # Must happen before mounting system_reserved so the node
            # has Ceph config/keyring available for CephFS mounts.
            if config.get('storage_backend') != 'nfs':
                if not state.get('ceph_joined'):
                    logging.info("=" * 60)
                    logging.info("Joining existing Ceph cluster...")
                    logging.info("=" * 60)
                    if self.ceph_joiner.join_ceph_cluster(config):
                        state['ceph_joined'] = True
                        save_state(state)
                        logging.info("✓ Joined Ceph cluster successfully")
                    else:
                        logging.error("✗ Failed to join Ceph cluster")
                        logging.error("Cannot proceed without Ceph — this is a critical failure")
                        return
            else:
                logging.info("NFS storage backend selected, skipping Ceph join")
                state['ceph_joined'] = True
                save_state(state)

            # Step 4: Mount system_reserved shared storage
            if not state.get('system_reserved_mounted'):
                logging.info("=" * 60)
                logging.info("Setting up system_reserved storage...")
                logging.info("=" * 60)
                if setup_system_reserved_storage(config):
                    state['system_reserved_mounted'] = True
                    save_state(state)
                    logging.info("✓ System reserved storage ready")
                elif config.get('storage_backend') in ('nfs', 'ceph'):
                    logging.error(
                        "✗ System reserved storage is required for "
                        f"'{config['storage_backend']}' backend but mount failed. "
                        "Cannot proceed."
                    )
                    return
                else:
                    logging.warning("System reserved storage not available, using local disk")
                    return
            else:
                logging.info("System reserved storage already mounted")
            
            # All join steps done → transition to active
            self._transition_to_active(config)
        
        else:
            logging.warning(f"Unknown mode: {mode}")
    
    def _transition_to_active(self, config):
        """Update config file mode from create/join to active"""
        config['mode'] = 'active'
        save_config(config)
        logging.info("All provisioning complete — mode set to 'active'")
    
    def _ensure_cluster_api(self, mode: str, is_master: bool):
        """Start the Cluster API if mode is create or active and it isn't running yet."""
        if is_master and mode in ('create', 'active') and self.cluster_api is None:
            self.cluster_api = ClusterAPI(
                vm_placement_registry=self.vm_placement_registry,
                cluster_coordinator=self.cluster_coordinator,
            )
            self.cluster_api.start()
            logging.info("Cluster API started (mode=%s)", mode)
    
    def deploy_local_hypervisor_agent(self, config: dict) -> bool:
        """Deploy CloudStack agent on local hypervisor node"""
        logging.info("Deploying hypervisor agent locally...")
        
        try:
            # Ensure playbook directory exists
            os.makedirs(self.ansible_manager.playbook_dir, exist_ok=True)
            
            # Create local inventory
            inventory_path = os.path.join(self.ansible_manager.playbook_dir, "local-hypervisor.ini")
            
            inventory_content = """[hypervisors]
localhost ansible_connection=local

[all:vars]
ansible_python_interpreter=/usr/bin/python3
"""
            
            with open(inventory_path, 'w') as f:
                f.write(inventory_content)
            
            logging.info(f"Created local inventory: {inventory_path}")
            
            # Get management server IP from config
            # For management nodes: use mgmt_ip (standalone) or ha_mgmt_ips[0] (HA)
            # For hypervisor nodes: use mgmt_server
            if config.get('ha_mode'):
                # HA mode - use VIP so agent connects through the virtual IP
                mgmt_server_ip = config.get('ha_vip') or config.get('ha_mgmt_ips', ['localhost'])[0]
            else:
                # Standalone mode - use mgmt_ip for create mode, mgmt_server for join mode
                mode = config.get('mode', 'create')
                if mode == 'create':
                    mgmt_server_ip = config.get('mgmt_ip', 'localhost')
                else:
                    mgmt_server_ip = config.get('mgmt_server', 'localhost')
            
            logging.info(f"Management server IP: {mgmt_server_ip}")
            
            # Prepare extra vars
            # Set Ceph monitor IP based on storage network configuration
            if config.get('storage_separate'):
                ceph_mon_ip = config.get('storage_ip')
                logging.info(f"Hypervisor agent: Ceph will use storage network IP: {ceph_mon_ip}")
            else:
                ceph_mon_ip = mgmt_server_ip
                logging.info(f"Hypervisor agent: Ceph will use management server IP: {ceph_mon_ip}")

            extra_vars = {
                'management_ip': config.get('host_ip', '').split('/')[0],  # Remove CIDR
                'storage_separate': config.get('storage_separate', False),
                'storage_backend': config.get('storage_backend', 'ceph'),
                'ceph_mon_ip': ceph_mon_ip,
                'nfs_server_ip': config.get('nfs_server_ip', ''),
                'mgmt_server_ip': mgmt_server_ip
            }
            
            # Add host cloudstack user credentials
            from src.credentials import get_or_create_host_credentials
            host_creds = get_or_create_host_credentials()
            extra_vars['cloudstack_host_password'] = host_creds.get('password', '')
            extra_vars['cloudstack_ssh_public_key'] = host_creds.get('ssh_public_key', '')
            
            logging.info("Hypervisor agent configuration:")
            logging.info(f"  Management IP: {extra_vars['management_ip']}")
            logging.info(f"  Storage separate: {extra_vars['storage_separate']}")
            logging.info(f"  Storage backend: {extra_vars['storage_backend']}")
            logging.info(f"  Management server: {extra_vars['mgmt_server_ip']}")
            
            # Run hypervisor playbook locally
            success = self.ansible_manager.run_playbook_with_inventory(
                'hypervisor-agent.yml',
                inventory_path,
                extra_vars
            )
            
            # Clean up inventory
            try:
                os.remove(inventory_path)
            except FileNotFoundError:
                pass
            except Exception as e:
                logging.warning(f"Could not remove inventory: {e}")
            
            if success:
                logging.info("=" * 60)
                logging.info("✓ Hypervisor agent deployed successfully!")
                logging.info("=" * 60)
                logging.info(f"Management Server: {mgmt_server_ip}")
                logging.info(f"Storage Backend: {extra_vars['storage_backend']}")
                logging.info("")
                logging.info("Agent is now running and ready to accept VMs")
                logging.info("Add this host via CloudStack management UI:")
                logging.info("  Infrastructure > Hosts > Add Host")
                logging.info("=" * 60)
                return True
            else:
                logging.error("Failed to deploy hypervisor agent")
                return False
                
        except Exception as e:
            logging.error(f"Error deploying hypervisor agent: {e}", exc_info=True)
            return False

    
    def start(self):
        """Start the controller"""
        logging.info("VController starting...")
        
        # Wait for config file to exist
        config_path = '/etc/cloudstack/config.yaml'
        while not os.path.exists(config_path):
            logging.info(f"Waiting for configuration file: {config_path}")
            time.sleep(10)
        
        logging.info("Configuration file found, starting services...")
        
        # NOTE: Node discovery and cluster coordinator are NOT started here.
        # They are deferred to handle_config_change() after network config,
        # and node discovery only runs on the master node.
        
        # Check if config already exists
        config = load_config()
        if config:
            logging.info("Found existing configuration, processing...")
            self.handle_config_change()
        
        # Start file watcher
        self.observer = start_watcher(self.handle_config_change)
        
        logging.info("=" * 60)
        logging.info("VController running")
        logging.info("=" * 60)
        if self.cluster_coordinator:
            logging.info(f"Cluster coordinator active on port 4321")
            logging.info(f"Cluster role: {'COORDINATOR' if self.cluster_coordinator.is_coordinator() else 'FOLLOWER'}")
        else:
            logging.info("Cluster coordinator will start after network configuration")
        logging.info(f"Current node: {self.local_ip}")
        logging.info("=" * 60)
        
        # Keep running
        try:
            while self.running:
                time.sleep(1)
        except KeyboardInterrupt:
            logging.info("Received interrupt signal")
        finally:
            self.stop()
    
    def stop(self):
        """Stop the controller"""
        logging.info("VController stopping...")
        self.running = False
        
        # Stop HA config poller (follower nodes)
        if self.ha_config_poller is not None:
            self.ha_config_poller.stop()
        
        # Stop VM health monitor (before cluster coordinator)
        if self.vm_health_monitor is not None:
            self.vm_health_monitor.stop()
        
        # Stop Cluster API
        if self.cluster_api:
            self.cluster_api.stop()
        
        # Stop cluster coordinator
        if self.cluster_coordinator:
            self.cluster_coordinator.stop()
        
        if self.observer:
            self.observer.stop()
            self.observer.join()
        
        logging.info("VController stopped")


def signal_handler(signum, frame):
    """Handle termination signals"""
    print("\nReceived signal, shutting down...")
    sys.exit(0)


def main():
    """Main entry point"""
    # Register signal handlers
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    # Start controller
    controller = VController()
    controller.start()


if __name__ == "__main__":
    main()
