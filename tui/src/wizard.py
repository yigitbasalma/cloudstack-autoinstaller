"""
Setup wizard for CloudStack installation
"""

import os
import yaml
from typing import Dict, Optional

from src.ui_components import (
    menu_select, input_field, confirm_config, show_message, multi_select
)
from src.validation import (
    validate_not_empty, validate_ip, validate_cidr,
    validate_ip_in_subnet, validate_same_subnet, validate_nfs_path,
    validate_domain, validate_hostname
)
from src.cluster_config import fetch_cluster_config, validate_topology
from src.utils import (
    get_network_interfaces_with_mac, get_available_disks,
    apply_temporary_network, remove_temporary_network
)


def merge_join_config(topology: dict, node_config: dict) -> dict:
    """Merge fetched cluster topology with collected node config.

    Args:
        topology: Cluster_Topology dict from coordinator node API.
        node_config: Node-specific config collected from operator.

    Returns:
        Merged dict with mode='join', coordinator_ip from topology.
    """
    # Only copy the topology fields that the joining node needs.
    # Internal fields like bridge/bond names and mgmt_server_ip are
    # either derived locally or not needed on follower nodes.
    TOPOLOGY_FIELDS = [
        "cluster_name", "storage_separate", "mgmt_bond", "storage_bond",
        "bond_mode", "mgmt_bridge_name", "storage_bridge_name",
        "mgmt_bond_name", "storage_bond_name", "storage_backend",
        "ceph_public_network", "ha_mode", "ha_vip", "ha_mgmt_ips",
        "mgmt_ip", "primary_dns", "secondary_dns", "nfs_server_ip",
        "nfs_primary_path", "nfs_secondary_path", "nfs_system_reserved_path",
        "public_separate", "guest_separate", "public_bond", "guest_bond",
        "domain",
    ]
    merged = {k: topology[k] for k in TOPOLOGY_FIELDS if k in topology}
    merged.update(node_config)
    merged["mode"] = "join"
    merged["is_master"] = False
    return merged


def setup_wizard(stdscr) -> Dict:
    """Run installation wizard with back navigation support"""
    
    config = {}
    step = 1
    
    while True:
        # Step 1: Select mode
        if step == 1:
            mode = menu_select(stdscr, "Cluster Setup", [
                "Create New Cluster",
                "Join Existing Cluster"
            ], allow_back=False)
            if mode is None:
                continue
            config['mode'] = 'create' if 'Create' in mode else 'join'
            if config['mode'] == 'join':
                step = 20
            else:
                config['is_master'] = True
                step = 2
        
        # Step 2: Cluster name
        elif step == 2:
            cluster_name = input_field(stdscr, "Enter Cluster Name:", 
                                      validate_not_empty, allow_back=True)
            if cluster_name is None:
                return {}  # Cancel
            if cluster_name == "<<BACK>>":
                step = 1
                continue
            config['cluster_name'] = cluster_name
            step = 3
        
        # Step 3: Network interfaces check
        elif step == 3:
            iface_info = get_network_interfaces_with_mac()
            if not iface_info:
                show_message(stdscr, "Error", "No network interfaces found!")
                step = 2
                continue
            config['_interfaces'] = [i['name'] for i in iface_info]
            # Map display label → interface name for selection steps
            config['_iface_labels'] = [i['label'] for i in iface_info]
            config['_label_to_name'] = {i['label']: i['name'] for i in iface_info}
            step = 4
        
        # Step 4: Management network bonding
        elif step == 4:
            mgmt_bond = menu_select(stdscr, "Management Network Configuration", [
                "Single Interface",
                "Bonded Interfaces"
            ], allow_back=True)
            if mgmt_bond is None:
                step = 2
                continue
            config['mgmt_bond'] = "Bonded" in mgmt_bond
            step = 5
        
        # Step 5: Select interfaces
        elif step == 5:
            labels = config.get('_iface_labels', [])
            label_to_name = config.get('_label_to_name', {})
            if config['mgmt_bond']:
                mgmt_labels = multi_select(stdscr, 
                    "Select interfaces for Management Bond (min 2)", 
                    labels, min_select=2, allow_back=True)
                if mgmt_labels is None:
                    step = 4
                    continue
                config['mgmt_interfaces'] = [label_to_name[l] for l in mgmt_labels]
            else:
                mgmt_label = menu_select(stdscr, 
                    "Select Management Interface", labels, allow_back=True)
                if mgmt_label is None:
                    step = 4
                    continue
                config['mgmt_interfaces'] = [label_to_name[mgmt_label]]
            step = 6
        
        # Step 6: Host IP with CIDR (for physical host interface)
        elif step == 6:
            host_ip_cidr = input_field(stdscr, "Host IP with CIDR (e.g., 192.168.1.5/24):", 
                                 validate_cidr, "Invalid IP/CIDR format", allow_back=True)
            if host_ip_cidr is None:
                return {}
            if host_ip_cidr == "<<BACK>>":
                step = 5
                continue
            
            # Parse IP and prefix
            ip, prefix = host_ip_cidr.split('/')
            config['host_ip'] = ip
            config['host_prefix'] = int(prefix)
            step = 7
        
        # Step 7: Host Gateway
        elif step == 7:
            host_gw = input_field(stdscr, "Host Gateway (e.g., 192.168.1.1):", 
                                 validate_ip, "Invalid IP address", allow_back=True)
            if host_gw is None:
                return {}
            if host_gw == "<<BACK>>":
                step = 6
                continue
            config['host_gw'] = host_gw
            step = 7.1
        
        # Step 7.1: Primary DNS
        elif step == 7.1:
            primary_dns = input_field(stdscr, "Primary DNS Server (e.g., 8.8.8.8):", 
                                     validate_ip, "Invalid IP address", allow_back=True)
            if primary_dns is None:
                return {}
            if primary_dns == "<<BACK>>":
                step = 7
                continue
            config['primary_dns'] = primary_dns
            step = 7.2
        
        # Step 7.2: Secondary DNS (optional)
        elif step == 7.2:
            secondary_dns = input_field(stdscr, "Secondary DNS Server (optional, press Enter to skip):", 
                                       validate_ip, "Invalid IP address", allow_back=True, allow_empty=True)
            if secondary_dns is None:
                return {}
            if secondary_dns == "<<BACK>>":
                step = 7.1
                continue
            if secondary_dns:
                config['secondary_dns'] = secondary_dns
            step = 8.5
        
        # Step 8.5: Storage Network Separation
        elif step == 8.5:
            storage_separate = menu_select(stdscr, "Storage Network Configuration", [
                "Same as Management Network",
                "Separate Storage Network"
            ], allow_back=True)
            if storage_separate is None:
                step = 7.2
                continue
            config['storage_separate'] = "Separate" in storage_separate
            
            if config['storage_separate']:
                step = 8.55  # Go to storage interface type selection
            else:
                step = 8.8  # Continue to Public Network separation
        
        # Step 8.55: Storage Network Interface Type (only if storage is separate)
        elif step == 8.55:
            storage_bond = menu_select(stdscr, "Storage Network Interface Configuration", [
                "Single Interface",
                "Bonded Interfaces"
            ], allow_back=True)
            if storage_bond is None:
                step = 8.5
                continue
            config['storage_bond'] = "Bonded" in storage_bond
            step = 8.56
        
        # Step 8.56: Select storage interfaces
        elif step == 8.56:
            labels = config.get('_iface_labels', [])
            label_to_name = config.get('_label_to_name', {})
            # Filter out already used interfaces
            used_interfaces = config.get('mgmt_interfaces', [])
            available_labels = [l for l in labels if label_to_name[l] not in used_interfaces]
            
            if not available_labels:
                show_message(stdscr, "Error", "No available interfaces for storage network!")
                step = 8.55
                continue
            
            if config['storage_bond']:
                storage_labels = multi_select(stdscr, 
                    "Select interfaces for Storage Bond (min 2)", 
                    available_labels, min_select=2, allow_back=True)
                if storage_labels is None:
                    step = 8.55
                    continue
                config['storage_interfaces'] = [label_to_name[l] for l in storage_labels]
            else:
                storage_label = menu_select(stdscr, 
                    "Select Storage Network Interface", available_labels, allow_back=True)
                if storage_label is None:
                    step = 8.55
                    continue
                config['storage_interfaces'] = [label_to_name[storage_label]]
            step = 8.6
        
        # Step 8.6: Storage Network IP
        elif step == 8.6:
            storage_ip_cidr = input_field(stdscr, "Storage Network IP with CIDR (e.g., 10.0.0.5/24):", 
                                 validate_cidr, "Invalid IP/CIDR format", allow_back=True)
            if storage_ip_cidr is None:
                return {}
            if storage_ip_cidr == "<<BACK>>":
                step = 8.56
                continue
            
            ip, prefix = storage_ip_cidr.split('/')
            config['storage_ip'] = ip
            config['storage_prefix'] = int(prefix)
            step = 8.7
        
        # Step 8.7: Storage Gateway
        elif step == 8.7:
            storage_gw = input_field(stdscr, "Storage Gateway (e.g., 10.0.0.1):", 
                                 validate_ip, "Invalid IP address", allow_back=True)
            if storage_gw is None:
                return {}
            if storage_gw == "<<BACK>>":
                step = 8.6
                continue
            config['storage_gw'] = storage_gw
            step = 8.8  # Go to Public Network separation
        
        # Step 8.8: Public Network Separation
        elif step == 8.8:
            public_separate = menu_select(stdscr, "Public Network Configuration", [
                "Same as Management Network",
                "Separate Public Network"
            ], allow_back=True)
            if public_separate is None:
                if config.get('storage_separate'):
                    step = 8.7
                else:
                    step = 8.5
                continue
            config['public_separate'] = "Separate" in public_separate
            
            if config['public_separate']:
                step = 8.81  # Go to public interface type selection
            else:
                step = 8.9  # Continue to Guest Network separation
        
        # Step 8.81: Public Network Interface Type (only if public is separate)
        elif step == 8.81:
            public_bond = menu_select(stdscr, "Public Network Interface Configuration", [
                "Single Interface",
                "Bonded Interfaces"
            ], allow_back=True)
            if public_bond is None:
                step = 8.8
                continue
            config['public_bond'] = "Bonded" in public_bond
            step = 8.82
        
        # Step 8.82: Select public interfaces
        elif step == 8.82:
            labels = config.get('_iface_labels', [])
            label_to_name = config.get('_label_to_name', {})
            # Filter out already used interfaces (mgmt + storage)
            used_interfaces = config.get('mgmt_interfaces', []) + config.get('storage_interfaces', [])
            available_labels = [l for l in labels if label_to_name[l] not in used_interfaces]
            
            if not available_labels:
                show_message(stdscr, "Error", "No available interfaces for public network!")
                step = 8.81
                continue
            
            if config['public_bond']:
                public_labels = multi_select(stdscr, 
                    "Select interfaces for Public Bond (min 2)", 
                    available_labels, min_select=2, allow_back=True)
                if public_labels is None:
                    step = 8.81
                    continue
                config['public_interfaces'] = [label_to_name[l] for l in public_labels]
            else:
                public_label = menu_select(stdscr, 
                    "Select Public Network Interface", available_labels, allow_back=True)
                if public_label is None:
                    step = 8.81
                    continue
                config['public_interfaces'] = [label_to_name[public_label]]
            step = 8.83
        
        # Step 8.83: Public Network IP
        elif step == 8.83:
            public_ip_cidr = input_field(stdscr, "Public Network IP with CIDR (e.g., 172.16.0.5/24):", 
                                 validate_cidr, "Invalid IP/CIDR format", allow_back=True)
            if public_ip_cidr is None:
                return {}
            if public_ip_cidr == "<<BACK>>":
                step = 8.82
                continue
            
            ip, prefix = public_ip_cidr.split('/')
            config['public_ip'] = ip
            config['public_prefix'] = int(prefix)
            step = 8.84
        
        # Step 8.84: Public Gateway
        elif step == 8.84:
            public_gw = input_field(stdscr, "Public Gateway (e.g., 172.16.0.1):", 
                                 validate_ip, "Invalid IP address", allow_back=True)
            if public_gw is None:
                return {}
            if public_gw == "<<BACK>>":
                step = 8.83
                continue
            config['public_gw'] = public_gw
            step = 8.9  # Go to Guest Network separation
        
        # Step 8.9: Guest Network Separation
        elif step == 8.9:
            # Dynamically build menu options based on public_separate
            if config.get('public_separate'):
                guest_options = [
                    "Same as Public Network",
                    "Same as Management Network",
                    "Separate Guest Network"
                ]
            else:
                guest_options = [
                    "Same as Management Network",
                    "Separate Guest Network"
                ]
            
            guest_separate = menu_select(stdscr, "Guest Network Configuration", 
                                        guest_options, allow_back=True)
            if guest_separate is None:
                if config.get('public_separate'):
                    step = 8.84
                else:
                    step = 8.8
                continue
            
            if "Same as Public" in guest_separate:
                config['guest_separate'] = False
                config['guest_uses_public'] = True
                step = 9  # Proceed to mode-specific config
            elif "Same as Management" in guest_separate:
                config['guest_separate'] = False
                config['guest_uses_public'] = False
                step = 9  # Proceed to mode-specific config
            else:
                config['guest_separate'] = True
                step = 8.91  # Go to guest interface type selection
        
        # Step 8.91: Guest Network Interface Type (only if guest is separate)
        elif step == 8.91:
            guest_bond = menu_select(stdscr, "Guest Network Interface Configuration", [
                "Single Interface",
                "Bonded Interfaces"
            ], allow_back=True)
            if guest_bond is None:
                step = 8.9
                continue
            config['guest_bond'] = "Bonded" in guest_bond
            step = 8.92
        
        # Step 8.92: Select guest interfaces
        elif step == 8.92:
            labels = config.get('_iface_labels', [])
            label_to_name = config.get('_label_to_name', {})
            # Filter out already used interfaces (mgmt + storage + public)
            used_interfaces = (config.get('mgmt_interfaces', []) + 
                             config.get('storage_interfaces', []) + 
                             config.get('public_interfaces', []))
            available_labels = [l for l in labels if label_to_name[l] not in used_interfaces]
            
            if not available_labels:
                show_message(stdscr, "Error", "No available interfaces for guest network!")
                step = 8.91
                continue
            
            if config['guest_bond']:
                guest_labels = multi_select(stdscr, 
                    "Select interfaces for Guest Bond (min 2)", 
                    available_labels, min_select=2, allow_back=True)
                if guest_labels is None:
                    step = 8.91
                    continue
                config['guest_interfaces'] = [label_to_name[l] for l in guest_labels]
            else:
                guest_label = menu_select(stdscr, 
                    "Select Guest Network Interface", available_labels, allow_back=True)
                if guest_label is None:
                    step = 8.91
                    continue
                config['guest_interfaces'] = [label_to_name[guest_label]]
            step = 8.93
        
        # Step 8.93: Guest Network IP
        elif step == 8.93:
            guest_ip_cidr = input_field(stdscr, "Guest Network IP with CIDR (e.g., 10.10.0.5/24):", 
                                 validate_cidr, "Invalid IP/CIDR format", allow_back=True)
            if guest_ip_cidr is None:
                return {}
            if guest_ip_cidr == "<<BACK>>":
                step = 8.92
                continue
            
            ip, prefix = guest_ip_cidr.split('/')
            config['guest_ip'] = ip
            config['guest_prefix'] = int(prefix)
            step = 8.94
        
        # Step 8.94: Guest Gateway
        elif step == 8.94:
            guest_gw = input_field(stdscr, "Guest Gateway (e.g., 10.10.0.1):", 
                                 validate_ip, "Invalid IP address", allow_back=True)
            if guest_gw is None:
                return {}
            if guest_gw == "<<BACK>>":
                step = 8.93
                continue
            config['guest_gw'] = guest_gw
            step = 9  # Proceed to mode-specific config
        
        # Step 9: Mode-specific configuration
        elif step == 9:
            if config['mode'] == 'create':
                step = 9.1  # Go to domain input
            else:
                step = 20  # Go to join cluster configuration
        
        # Step 9.1: Domain input (create mode)
        elif step == 9.1:
            domain = input_field(stdscr, "Domain (default: cloud.local):",
                                validate_domain, "Invalid domain name",
                                allow_back=True, allow_empty=True)
            if domain is None:
                return {}
            if domain == "<<BACK>>":
                if config.get('guest_separate'):
                    step = 8.94
                else:
                    step = 8.9
                continue
            config['domain'] = domain if domain else 'cloud.local'
            step = 9.2
        
        # Step 9.2: Physical host hostname input (create mode)
        elif step == 9.2:
            hostname = input_field(stdscr, "Hostname (default: cloudstack-installer):",
                                  validate_hostname, "Invalid hostname",
                                  allow_back=True, allow_empty=True)
            if hostname is None:
                return {}
            if hostname == "<<BACK>>":
                step = 9.1
                continue
            config['hostname'] = hostname if hostname else 'cloudstack-installer'
            step = 9.3
        
        # Step 9.3: VM hostname input steps
        elif step == 9.3:
            # Determine which VMs will be created based on HA mode
            # At this point we don't know HA mode yet (it's step 10),
            # so we defer VM hostname collection to after HA mode is decided.
            # Store a marker to collect VM hostnames after HA config.
            config['vm_hostnames'] = {}
            step = 10  # Go to HA mode selection
        
        # Step 10: HA Mode selection (Management only)
        elif step == 10:
            ha_mode = menu_select(stdscr, "High Availability Mode", [
                "Standalone (Single Management Server)",
                "HA Mode (3 Management Servers)"
            ], allow_back=True)
            if ha_mode is None:
                if config.get('guest_separate'):
                    step = 8.94
                else:
                    step = 8.9
                continue
            config['ha_mode'] = 'HA Mode' in ha_mode
            step = 11
        
        # Step 11: HA configuration or skip to standalone VM IPs
        elif step == 11:
            if config['ha_mode']:
                show_message(stdscr, "HA Mode", 
                           "HA Mode requires 3 management servers with separate IPs", 
                           wait=True)
                step = 12
            else:
                step = 11.1  # Go to standalone management VM IP
        
        # Step 11.1: Standalone - Management VM IP
        elif step == 11.1:
            mgmt_ip = input_field(stdscr, "Management VM IP (e.g., 192.168.1.10):", 
                                 validate_ip, "Invalid IP address", allow_back=True)
            if mgmt_ip is None:
                return {}
            if mgmt_ip == "<<BACK>>":
                step = 10
                continue
            config['mgmt_ip'] = mgmt_ip
            if config.get('storage_separate'):
                step = 11.2  # Ask for mgmt VM storage IP
            else:
                step = 15  # Skip to DB configuration
        
        # Step 11.2: Standalone - Management VM Storage IP (only if storage is separate)
        elif step == 11.2:
            mgmt_storage_ip = input_field(stdscr, 
                "Management VM Storage Network IP (e.g., 10.0.0.10):", 
                validate_ip, "Invalid IP address", allow_back=True)
            if mgmt_storage_ip is None:
                return {}
            if mgmt_storage_ip == "<<BACK>>":
                step = 11.1
                continue
            config['mgmt_storage_ip'] = mgmt_storage_ip
            step = 15  # Skip to DB configuration
        
        # Steps 12-14: HA IPs collection
        elif step == 12:
            # Collect 3 management IPs
            mgmt_ips = []
            for i in range(1, 4):
                ip = input_field(stdscr, f"Management Server {i} IP (e.g., 192.168.1.1{i}):", 
                               validate_ip, "Invalid IP address", allow_back=True)
                if ip is None:
                    return {}
                if ip == "<<BACK>>":
                    if i == 1:
                        step = 10
                        break
                    continue
                mgmt_ips.append(ip)
            if step == 10:
                continue
            config['ha_mgmt_ips'] = mgmt_ips
            if config.get('storage_separate'):
                step = 13  # Collect HA storage IPs
            else:
                step = 13.5  # Skip to MySQL IPs
        
        elif step == 13:
            # Collect 3 storage IPs
            storage_ips = []
            for i in range(1, 4):
                ip = input_field(stdscr, f"Storage Network IP {i} (e.g., 10.0.0.1{i}):", 
                               validate_ip, "Invalid IP address", allow_back=True)
                if ip is None:
                    return {}
                if ip == "<<BACK>>":
                    if i == 1:
                        step = 12
                        break
                    continue
                storage_ips.append(ip)
            if step == 12:
                continue
            config['ha_storage_ips'] = storage_ips
            step = 13.5  # Go to MySQL IPs
        
        elif step == 13.5:
            # Collect 3 MySQL IPs
            mysql_ips = []
            for i in range(1, 4):
                ip = input_field(stdscr, f"MySQL Server {i} IP (e.g., 10.0.1.1{i}):", 
                               validate_ip, "Invalid IP address", allow_back=True)
                if ip is None:
                    return {}
                if ip == "<<BACK>>":
                    if i == 1:
                        step = 13
                        break
                    continue
                mysql_ips.append(ip)
            if step == 13:
                continue
            config['ha_mysql_ips'] = mysql_ips
            step = 14
        
        elif step == 14:
            # Virtual IP
            vip = input_field(stdscr, "Virtual IP for HA Cluster (e.g., 192.168.1.100):", 
                            validate_ip, "Invalid IP address", allow_back=True)
            if vip is None:
                return {}
            if vip == "<<BACK>>":
                step = 13.5
                continue
            config['ha_vip'] = vip
            step = 15
        
        # Step 15: Database configuration mode
        elif step == 15:
            db_mode = menu_select(stdscr, "Database Configuration", [
                "Create MySQL VM automatically (recommended)",
                "Use existing external database"
            ], allow_back=True)
            if db_mode is None:
                if config.get('ha_mode'):
                    step = 14
                elif config.get('storage_separate'):
                    step = 11.2
                else:
                    step = 11.1
                continue
            config['db_mode'] = 'auto' if 'automatically' in db_mode else 'external'
            
            if config['db_mode'] == 'auto':
                step = 15.1  # Go to MySQL IP configuration
            else:
                step = 15.5  # Go to external DB host configuration
        
        # Step 15.1: MySQL VM IP (for auto-created MySQL VM)
        elif step == 15.1:
            if config.get('ha_mode'):
                # HA mode already collected MySQL IPs in step 13.5
                # Use first MySQL IP as db_host
                config['db_host'] = config.get('ha_mysql_ips', ['192.168.1.11'])[0]
                step = 16
            else:
                # Standalone mode - collect single MySQL IP
                mysql_ip = input_field(stdscr, "MySQL VM IP (e.g., 192.168.1.11):", 
                                      validate_ip, "Invalid IP address", allow_back=True)
                if mysql_ip is None:
                    return {}
                if mysql_ip == "<<BACK>>":
                    step = 15
                    continue
                config['mysql_ip'] = mysql_ip
                config['db_host'] = mysql_ip
                step = 16
        
        # Step 15.5: External database host
        elif step == 15.5:
            db_host = input_field(stdscr, "External Database IP:", 
                                 validate_ip, "Invalid IP address", allow_back=True)
            if db_host is None:
                return {}
            if db_host == "<<BACK>>":
                step = 15
                continue
            config['db_host'] = db_host
            config['db_mode'] = 'external'
            step = 16
        
        # Step 16: Storage Backend Selection (Create mode only)
        elif step == 16:
            if config['mode'] == 'create':
                # Present storage backend selection menu
                storage_choice = menu_select(stdscr, "Storage Backend", [
                    "Ceph (distributed storage)",
                    "Local (single node)",
                    "NFS (external NFS server)"
                ], allow_back=True)
                if storage_choice is None:
                    step = 15.1 if config.get('db_mode') == 'auto' else 15.5
                    continue

                if "NFS" in storage_choice:
                    config['storage_backend'] = 'nfs'
                    # Prompt for NFS server IP
                    nfs_ip = input_field(stdscr, "NFS Server IP (e.g., 192.168.1.200):",
                                         validate_ip, "Invalid IP address", allow_back=True)
                    if nfs_ip is None:
                        return {}
                    if nfs_ip == "<<BACK>>":
                        # Go back to storage backend selection
                        step = 16
                        continue
                    config['nfs_server_ip'] = nfs_ip

                    # Prompt for NFS share paths
                    nfs_primary = input_field(stdscr,
                        "NFS Primary Share Path [/export/primary]:",
                        validate_nfs_path, "Invalid path (must be absolute)",
                        allow_back=True, allow_empty=True)
                    if nfs_primary is None:
                        return {}
                    if nfs_primary == "<<BACK>>":
                        step = 16
                        continue
                    config['nfs_primary_path'] = nfs_primary or "/export/primary"

                    nfs_secondary = input_field(stdscr,
                        "NFS Secondary Share Path [/export/secondary]:",
                        validate_nfs_path, "Invalid path (must be absolute)",
                        allow_back=True, allow_empty=True)
                    if nfs_secondary is None:
                        return {}
                    if nfs_secondary == "<<BACK>>":
                        step = 16
                        continue
                    config['nfs_secondary_path'] = nfs_secondary or "/export/secondary"

                    nfs_sysreserved = input_field(stdscr,
                        "NFS System Reserved Share Path [/export/system_reserved]:",
                        validate_nfs_path, "Invalid path (must be absolute)",
                        allow_back=True, allow_empty=True)
                    if nfs_sysreserved is None:
                        return {}
                    if nfs_sysreserved == "<<BACK>>":
                        step = 16
                        continue
                    config['nfs_system_reserved_path'] = nfs_sysreserved or "/export/system_reserved"

                    step = 17  # Go to VM hostname collection
                elif "Local" in storage_choice:
                    config['storage_backend'] = 'local'
                    step = 17  # Go to VM hostname collection
                else:
                    # Ceph selected
                    config['storage_backend'] = 'ceph'

                    # Determine Ceph network (use storage network if available, otherwise management)
                    if config.get('storage_separate'):
                        ceph_network_ip = config.get('storage_ip')
                        ceph_network_prefix = config.get('storage_prefix', 24)
                        import ipaddress
                        network = ipaddress.IPv4Network(f"{ceph_network_ip}/{ceph_network_prefix}", strict=False)
                        config['ceph_public_network'] = str(network)
                    else:
                        host_ip = config.get('host_ip')
                        host_prefix = config.get('host_prefix', 24)
                        import ipaddress
                        network = ipaddress.IPv4Network(f"{host_ip}/{host_prefix}", strict=False)
                        config['ceph_public_network'] = str(network)

                    # Get available disks for Ceph OSDs
                    available_disks = get_available_disks()

                    if not available_disks:
                        show_message(stdscr, "Warning",
                            "No additional disks found for Ceph storage.\n"
                            "Ceph requires dedicated disks for OSDs.\n"
                            "You can add disks later and expand Ceph.", wait=True)
                        config['ceph_osd_disks'] = []
                        step = 17  # Go to VM hostname collection
                    else:
                        # Show disk selection
                        disk_labels = [disk['label'] for disk in available_disks]
                        selected_disks = multi_select(stdscr,
                            "Select disks for Ceph OSDs (min 1, recommended 3+)\n"
                            "These disks will be wiped and used exclusively by Ceph",
                            disk_labels, min_select=0, allow_back=True)

                        if selected_disks is None:
                            step = 15.1 if config.get('db_mode') == 'auto' else 15.5
                            continue

                        # Validate at least one disk is selected
                        if len(selected_disks) == 0:
                            show_message(stdscr, "Error",
                                "You must select at least one disk for Ceph storage.\n"
                                "Ceph requires dedicated disks for OSDs.\n\n"
                                "If you don't have additional disks, you can add them later\n"
                                "and expand the Ceph cluster.", wait=True)
                            continue

                        # Map selected labels back to device names
                        selected_devices = []
                        for label in selected_disks:
                            for disk in available_disks:
                                if disk['label'] == label:
                                    selected_devices.append(disk['device'])
                                    break

                        config['ceph_osd_disks'] = selected_devices
                        step = 17  # Go to VM hostname collection
            else:
                # Join mode - skip Ceph config (handled in step 22)
                step = 20
        
        # Step 17: VM hostname collection (create mode, after HA/storage config is known)
        elif step == 17:
            vm_hostnames = config.get('vm_hostnames', {})
            
            if config.get('ha_mode'):
                # HA mode: management VMs 1-3, mysql VMs 1-3, haproxy VMs 1-2
                vm_list = []
                for i in range(1, 4):
                    vm_list.append(f"cloudstack-management-{i}")
                for i in range(1, 4):
                    vm_list.append(f"cloudstack-mysql-{i}")
                for i in range(1, 3):
                    vm_list.append(f"cloudstack-haproxy-{i}")
            else:
                # Standalone mode: management-1 and mysql-1
                vm_list = ["cloudstack-management-1", "cloudstack-mysql-1"]
            
            # Prompt for each VM hostname
            back_to_step = 16
            for idx, vm_name in enumerate(vm_list):
                vm_hostname = input_field(stdscr,
                    f"Hostname for {vm_name} (default: {vm_name}):",
                    validate_hostname, "Invalid hostname",
                    allow_back=True, allow_empty=True)
                if vm_hostname is None:
                    return {}
                if vm_hostname == "<<BACK>>":
                    if idx == 0:
                        step = 16
                    else:
                        # Remove the previous VM hostname and re-prompt
                        prev_vm = vm_list[idx - 1]
                        vm_hostnames.pop(prev_vm, None)
                        # We can't easily go back in a loop, so restart step 17
                        config['vm_hostnames'] = vm_hostnames
                        step = 17
                    break
                vm_hostnames[vm_name] = vm_hostname if vm_hostname else vm_name
            else:
                # Loop completed without break
                config['vm_hostnames'] = vm_hostnames
                step = 99
            continue
        
        # ── Join mode ──────────────────────────────────────────────
        # Step 20: Select management interface(s)
        elif step == 20:
            iface_info = get_network_interfaces_with_mac()
            if not iface_info:
                show_message(stdscr, "Error", "No network interfaces found!")
                step = 1
                continue
            config['_interfaces'] = [i['name'] for i in iface_info]
            config['_iface_labels'] = [i['label'] for i in iface_info]
            config['_label_to_name'] = {i['label']: i['name'] for i in iface_info}

            # We don't know bond setting yet (comes from topology), so ask
            # for a single interface first.  After topology fetch we may
            # re-ask if bonding is required.
            labels = config['_iface_labels']
            label_to_name = config['_label_to_name']
            mgmt_label = menu_select(stdscr,
                "Select Management Interface for initial connectivity",
                labels, allow_back=True)
            if mgmt_label is None:
                step = 1
                continue
            mgmt_interface = label_to_name[mgmt_label]
            config['_temp_interface'] = mgmt_interface
            config['mgmt_interfaces'] = [mgmt_interface]

            if os.environ.get("TUI_DEV_MODE"):
                step = 20.05
            else:
                step = 20.02

        # Step 20.02: Host IP with CIDR
        elif step == 20.02:
            host_ip_cidr = input_field(stdscr,
                "Host IP with CIDR (e.g., 192.168.1.50/24):",
                validate_cidr, "Invalid IP/CIDR format", allow_back=True)
            if host_ip_cidr is None:
                return {}
            if host_ip_cidr == "<<BACK>>":
                step = 20
                continue
            ip, prefix = host_ip_cidr.split('/')
            config['host_ip'] = ip
            config['host_prefix'] = int(prefix)
            config['_host_ip_cidr'] = host_ip_cidr
            step = 20.03

        # Step 20.03: Gateway
        elif step == 20.03:
            host_gw = input_field(stdscr, "Host Gateway (e.g., 192.168.1.1):",
                                  validate_ip, "Invalid IP address", allow_back=True)
            if host_gw is None:
                return {}
            if host_gw == "<<BACK>>":
                step = 20.02
                continue
            if not validate_same_subnet(config['_host_ip_cidr'], host_gw):
                show_message(stdscr, "Validation Error",
                             "Gateway must be in the same subnet as the host IP.")
                continue
            config['host_gw'] = host_gw
            step = 20.04

        # Step 20.04: Apply temporary network on the selected interface
        elif step == 20.04:
            iface = config['_temp_interface']
            ip_cidr = config['_host_ip_cidr']
            gw = config['host_gw']
            result = apply_temporary_network(iface, ip_cidr, gw)
            if not result["ok"]:
                choice = menu_select(stdscr,
                    f"Failed to configure network: {result['error']}", [
                        "Retry",
                        "Go back and change settings",
                        "Cancel"
                    ], allow_back=False)
                if choice == "Retry":
                    continue
                elif choice and "Go back" in choice:
                    step = 20
                    continue
                else:
                    remove_temporary_network(iface, ip_cidr, gw)
                    return {}
            config['_temp_net_applied'] = True
            step = 20.05

        # Step 20.05: Coordinator IP
        elif step == 20.05:
            coordinator_ip = input_field(stdscr, "Coordinator IP:",
                                      validate_ip, "Invalid IP address", allow_back=True)
            if coordinator_ip is None:
                # Cleanup temp network on cancel
                if config.get('_temp_net_applied'):
                    remove_temporary_network(
                        config['_temp_interface'],
                        config['_host_ip_cidr'],
                        config['host_gw'])
                return {}
            if coordinator_ip == "<<BACK>>":
                step = 20.03
                continue
            config['coordinator_ip'] = coordinator_ip
            step = 20.06

        # Step 20.06: Fetch cluster topology from coordinator node
        elif step == 20.06:
            result = fetch_cluster_config(config['coordinator_ip'])
            if not result["ok"]:
                choice = menu_select(stdscr, f"Error: {result['error']}", [
                    "Retry",
                    "Enter a different IP",
                    "Cancel"
                ], allow_back=False)
                if choice == "Retry":
                    step = 20.06
                elif choice == "Enter a different IP":
                    step = 20.05
                else:
                    if config.get('_temp_net_applied'):
                        remove_temporary_network(
                            config['_temp_interface'],
                            config['_host_ip_cidr'],
                            config['host_gw'])
                    return {}
                continue

            topology = result["topology"]
            valid, msg = validate_topology(topology)
            if not valid:
                choice = menu_select(stdscr,
                    f"Incompatible cluster version: {msg}", [
                        "Retry",
                        "Enter a different IP",
                        "Cancel"
                    ], allow_back=False)
                if choice == "Retry":
                    step = 20.06
                elif choice == "Enter a different IP":
                    step = 20.05
                else:
                    if config.get('_temp_net_applied'):
                        remove_temporary_network(
                            config['_temp_interface'],
                            config['_host_ip_cidr'],
                            config['host_gw'])
                    return {}
                continue

            config['_topology'] = topology
            step = 20.2
        
        # Step 20.2: Display inherited cluster settings summary
        elif step == 20.2:
            topology = config['_topology']
            summary = {
                "Cluster Name": topology.get("cluster_name", ""),
                "Domain": topology.get("domain", "cloud.local"),
                "Storage Separate": topology.get("storage_separate", False),
                "Mgmt Bond": topology.get("mgmt_bond", False),
                "Storage Bond": topology.get("storage_bond", False),
                "Bond Mode": topology.get("bond_mode", ""),
                "Mgmt Bridge": topology.get("mgmt_bridge_name", ""),
                "Storage Bridge": topology.get("storage_bridge_name", ""),
                "Mgmt Bond Name": topology.get("mgmt_bond_name", ""),
                "Storage Bond Name": topology.get("storage_bond_name", ""),
                "Storage Backend": topology.get("storage_backend", ""),
                "Ceph Public Network": topology.get("ceph_public_network", ""),
                "Coordinator IP": config.get("coordinator_ip", ""),
                "Primary DNS": topology.get("primary_dns", ""),
                "Secondary DNS": topology.get("secondary_dns", ""),
            }
            if topology.get("ha_mode"):
                summary["HA Mode"] = True
                summary["HA VIP"] = topology.get("ha_vip", "")
                summary["Management Server IPs"] = ", ".join(topology.get("ha_mgmt_ips", []))
            else:
                summary["Management Server IP"] = topology.get("mgmt_ip", "")
            if topology.get("storage_backend") == "nfs":
                summary["NFS Server IP"] = topology.get("nfs_server_ip", "")
                summary["NFS Primary Path"] = topology.get("nfs_primary_path", "/export/primary")
                summary["NFS Secondary Path"] = topology.get("nfs_secondary_path", "/export/secondary")
                summary["NFS System Reserved Path"] = topology.get("nfs_system_reserved_path", "/export/system_reserved")
            if topology.get("public_separate"):
                summary["Public Network"] = "Separate"
                summary["Public Bond"] = topology.get("public_bond", False)
            else:
                summary["Public Network"] = "Same as Management"
            if topology.get("guest_separate"):
                summary["Guest Network"] = "Separate"
                summary["Guest Bond"] = topology.get("guest_bond", False)
            else:
                summary["Guest Network"] = "Same as " + ("Public" if topology.get("public_separate") else "Management")
            if confirm_config(stdscr, summary):
                # Inherit DNS from topology
                config['primary_dns'] = topology.get("primary_dns", "")
                if topology.get("secondary_dns"):
                    config['secondary_dns'] = topology["secondary_dns"]
                step = 20.21
            else:
                step = 20.05  # Return to coordinator IP prompt

        # Step 20.21: Physical host hostname prompt (join mode)
        elif step == 20.21:
            hostname = input_field(stdscr, "Hostname (default: cloudstack-installer):",
                                  validate_hostname, "Invalid hostname",
                                  allow_back=True, allow_empty=True)
            if hostname is None:
                return {}
            if hostname == "<<BACK>>":
                step = 20.2
                continue
            config['hostname'] = hostname if hostname else 'cloudstack-installer'
            step = 20.22

        # Step 20.22: VM hostname prompts (join mode)
        elif step == 20.22:
            # In join mode, typically no VMs are provisioned on the joining node
            # (only hypervisor agent is deployed). If VMs are provisioned, prompt.
            # For now, initialize empty vm_hostnames and proceed.
            topology = config['_topology']
            vm_hostnames = config.get('vm_hostnames', {})
            
            # Determine if VMs will be provisioned on this joining node
            # In standard join mode, no VMs are created on the joining node
            # so we skip VM hostname prompts unless HA mode requires it
            # (future expansion). For now, just initialize and proceed.
            config['vm_hostnames'] = vm_hostnames
            step = 20.4

        # Step 20.4: Re-select management interfaces if bonding required
        elif step == 20.4:
            topology = config['_topology']
            labels = config.get('_iface_labels', [])
            label_to_name = config.get('_label_to_name', {})
            if topology.get("mgmt_bond"):
                # Bonding required — need at least 2 interfaces
                mgmt_labels = multi_select(stdscr,
                    "Select interfaces for Management Bond (min 2)",
                    labels, min_select=2, allow_back=True)
                if mgmt_labels is None:
                    step = 20.2
                    continue
                config['mgmt_interfaces'] = [label_to_name[l] for l in mgmt_labels]
            # else: single interface already selected in step 20
            step = 20.8
        
        # Step 20.8: Collect storage config (conditional on storage_separate and storage_bond)
        elif step == 20.8:
            topology = config['_topology']
            if not topology.get("storage_separate"):
                # No separate storage - skip to Public Network check
                if topology.get("public_separate"):
                    step = 20.81
                elif topology.get("guest_separate"):
                    step = 20.84
                else:
                    step = 22
                continue
            
            # Storage IP with CIDR
            storage_ip_cidr = input_field(stdscr,
                "Storage Network IP with CIDR (e.g., 10.0.0.5/24):",
                validate_cidr, "Invalid IP/CIDR format", allow_back=True)
            if storage_ip_cidr is None:
                return {}
            if storage_ip_cidr == "<<BACK>>":
                step = 20.4
                continue
            
            s_ip, s_prefix = storage_ip_cidr.split('/')
            ceph_net = topology.get("ceph_public_network", "")
            if ceph_net and not validate_ip_in_subnet(s_ip, ceph_net):
                show_message(stdscr, "Validation Error",
                             f"Storage IP must be within {ceph_net}")
                continue
            
            config['storage_ip'] = s_ip
            config['storage_prefix'] = int(s_prefix)
            
            # Storage gateway
            storage_gw = input_field(stdscr, "Storage Gateway (e.g., 10.0.0.1):",
                                     validate_ip, "Invalid IP address", allow_back=True)
            if storage_gw is None:
                return {}
            if storage_gw == "<<BACK>>":
                step = 20.4
                continue
            config['storage_gw'] = storage_gw
            
            # Storage interfaces
            labels = config.get('_iface_labels', [])
            label_to_name = config.get('_label_to_name', {})
            used_interfaces = config.get('mgmt_interfaces', [])
            available_labels = [l for l in labels if label_to_name[l] not in used_interfaces]
            
            if not available_labels:
                show_message(stdscr, "Error", "No available interfaces for storage network!")
                continue
            
            if topology.get("storage_bond"):
                storage_labels = multi_select(stdscr,
                    "Select interfaces for Storage Bond (min 2)",
                    available_labels, min_select=2, allow_back=True)
                if storage_labels is None:
                    continue
                config['storage_interfaces'] = [label_to_name[l] for l in storage_labels]
            else:
                storage_label = menu_select(stdscr,
                    "Select Storage Network Interface", available_labels, allow_back=True)
                if storage_label is None:
                    continue
                config['storage_interfaces'] = [label_to_name[storage_label]]
            
            # After storage config, proceed to Public/Guest network steps
            if topology.get("public_separate"):
                step = 20.81
            elif topology.get("guest_separate"):
                step = 20.84
            else:
                step = 22
        
        # Step 20.81: Public Network IP with CIDR (join mode)
        elif step == 20.81:
            public_ip_cidr = input_field(stdscr,
                "Public Network IP with CIDR (e.g., 172.16.0.5/24):",
                validate_cidr, "Invalid IP/CIDR format", allow_back=True)
            if public_ip_cidr is None:
                return {}
            if public_ip_cidr == "<<BACK>>":
                step = 20.8
                continue
            
            ip, prefix = public_ip_cidr.split('/')
            config['public_ip'] = ip
            config['public_prefix'] = int(prefix)
            step = 20.82
        
        # Step 20.82: Public Gateway (join mode)
        elif step == 20.82:
            public_gw = input_field(stdscr, "Public Gateway (e.g., 172.16.0.1):",
                                    validate_ip, "Invalid IP address", allow_back=True)
            if public_gw is None:
                return {}
            if public_gw == "<<BACK>>":
                step = 20.81
                continue
            config['public_gw'] = public_gw
            step = 20.83
        
        # Step 20.83: Public Network interface selection (join mode)
        elif step == 20.83:
            topology = config['_topology']
            labels = config.get('_iface_labels', [])
            label_to_name = config.get('_label_to_name', {})
            # Filter out mgmt + storage interfaces
            used_interfaces = (config.get('mgmt_interfaces', []) +
                             config.get('storage_interfaces', []))
            available_labels = [l for l in labels if label_to_name[l] not in used_interfaces]
            
            if not available_labels:
                show_message(stdscr, "Error", "No available interfaces for public network!")
                step = 20.82
                continue
            
            if topology.get("public_bond"):
                public_labels = multi_select(stdscr,
                    "Select interfaces for Public Bond (min 2)",
                    available_labels, min_select=2, allow_back=True)
                if public_labels is None:
                    step = 20.82
                    continue
                config['public_interfaces'] = [label_to_name[l] for l in public_labels]
            else:
                public_label = menu_select(stdscr,
                    "Select Public Network Interface", available_labels, allow_back=True)
                if public_label is None:
                    step = 20.82
                    continue
                config['public_interfaces'] = [label_to_name[public_label]]
            
            # After public interfaces, proceed to Guest Network check
            if topology.get("guest_separate"):
                step = 20.84
            else:
                step = 22
        
        # Step 20.84: Guest Network IP with CIDR (join mode)
        elif step == 20.84:
            guest_ip_cidr = input_field(stdscr,
                "Guest Network IP with CIDR (e.g., 10.10.0.5/24):",
                validate_cidr, "Invalid IP/CIDR format", allow_back=True)
            if guest_ip_cidr is None:
                return {}
            if guest_ip_cidr == "<<BACK>>":
                topology = config['_topology']
                if topology.get("public_separate"):
                    step = 20.83
                else:
                    step = 20.8
                continue
            
            ip, prefix = guest_ip_cidr.split('/')
            config['guest_ip'] = ip
            config['guest_prefix'] = int(prefix)
            step = 20.85
        
        # Step 20.85: Guest Gateway (join mode)
        elif step == 20.85:
            guest_gw = input_field(stdscr, "Guest Gateway (e.g., 10.10.0.1):",
                                   validate_ip, "Invalid IP address", allow_back=True)
            if guest_gw is None:
                return {}
            if guest_gw == "<<BACK>>":
                step = 20.84
                continue
            config['guest_gw'] = guest_gw
            step = 20.86
        
        # Step 20.86: Guest Network interface selection (join mode)
        elif step == 20.86:
            topology = config['_topology']
            labels = config.get('_iface_labels', [])
            label_to_name = config.get('_label_to_name', {})
            # Filter out mgmt + storage + public interfaces
            used_interfaces = (config.get('mgmt_interfaces', []) +
                             config.get('storage_interfaces', []) +
                             config.get('public_interfaces', []))
            available_labels = [l for l in labels if label_to_name[l] not in used_interfaces]
            
            if not available_labels:
                show_message(stdscr, "Error", "No available interfaces for guest network!")
                step = 20.85
                continue
            
            if topology.get("guest_bond"):
                guest_labels = multi_select(stdscr,
                    "Select interfaces for Guest Bond (min 2)",
                    available_labels, min_select=2, allow_back=True)
                if guest_labels is None:
                    step = 20.85
                    continue
                config['guest_interfaces'] = [label_to_name[l] for l in guest_labels]
            else:
                guest_label = menu_select(stdscr,
                    "Select Guest Network Interface", available_labels, allow_back=True)
                if guest_label is None:
                    step = 20.85
                    continue
                config['guest_interfaces'] = [label_to_name[guest_label]]
            
            step = 22
        
        # Step 22: Ceph OSD disk selection for join mode
        elif step == 22:
            # Skip Ceph OSD selection when storage backend is NFS or local
            topology_backend = config.get('_topology', {}).get('storage_backend')
            if topology_backend == 'nfs' or topology_backend == 'local':
                step = 20.9
                continue

            available_disks = get_available_disks()
            
            if not available_disks:
                show_message(stdscr, "Warning", 
                    "No additional disks found for Ceph storage.\n"
                    "Ceph requires dedicated disks for OSDs.\n"
                    "You can add disks later and expand Ceph.", wait=True)
                config['ceph_osd_disks'] = []
                step = 20.9
            else:
                disk_labels = [disk['label'] for disk in available_disks]
                selected_disks = multi_select(stdscr,
                    "Select disks for Ceph OSDs (min 1, recommended 3+)\n"
                    "These disks will be wiped and used exclusively by Ceph",
                    disk_labels, min_select=0, allow_back=True)
                
                if selected_disks is None:
                    step = 20.8
                    continue
                
                # Map selected labels back to device names
                selected_devices = []
                for label in selected_disks:
                    for disk in available_disks:
                        if disk['label'] == label:
                            selected_devices.append(disk['device'])
                            break
                
                config['ceph_osd_disks'] = selected_devices
                step = 20.9
        
        # Step 20.9: Merge topology + node config and write to config file
        elif step == 20.9:
            topology = config.pop('_topology', {})
            host_ip_cidr = config.pop('_host_ip_cidr', None)
            interfaces = config.pop('_interfaces', None)
            config.pop('_temp_interface', None)
            config.pop('_temp_net_applied', None)
            config.pop('_iface_labels', None)
            config.pop('_label_to_name', None)
            
            node_config = {k: v for k, v in config.items()
                          if k not in ('mode', '_topology', '_host_ip_cidr',
                                       '_interfaces', '_temp_interface',
                                       '_temp_net_applied',
                                       '_iface_labels', '_label_to_name')}
            
            merged = merge_join_config(topology, node_config)
            config = merged
            step = 99
        
        # Step 99: Confirmation
        elif step == 99:
            # Clean up temporary keys
            for tmp_key in ('_interfaces', '_topology', '_host_ip_cidr',
                            '_temp_interface', '_temp_net_applied',
                            '_iface_labels', '_label_to_name'):
                config.pop(tmp_key, None)
            
            # Ensure domain defaults are set
            if not config.get('domain'):
                config['domain'] = 'cloud.local'
            
            if confirm_config(stdscr, config):
                # For join mode, write merged config to /etc/cloudstack/config.yaml
                if config.get('mode') == 'join':
                    try:
                        os.makedirs("/etc/cloudstack", exist_ok=True)
                        with open("/etc/cloudstack/config.yaml", "w") as f:
                            yaml.dump(config, f, default_flow_style=False)
                    except OSError as e:
                        show_message(stdscr, "Error",
                                     f"Failed to write config: {e}")
                        continue
                return config
            else:
                # Start over
                config = {}
                step = 1
