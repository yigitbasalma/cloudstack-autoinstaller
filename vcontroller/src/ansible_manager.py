"""
Ansible inventory and playbook management
"""

import json
import os
import secrets
import subprocess
from typing import Dict, List

from .config import log, resolve_mysql_ip
from .credentials import get_mysql_credentials, get_ssh_private_key_path
from .cloudinit import _build_hosts_entries

EXTRA_VARS_TMP_DIR = "/var/lib/vcontroller/credentials/tmp"


class AnsibleManager:
    """Manage Ansible inventory and playbook execution"""
    
    def __init__(self, playbook_dir: str = "/opt/cloudstack-installer/vcontroller/playbooks"):
        self.playbook_dir = playbook_dir
        self.inventory_path = os.path.join(playbook_dir, "inventory.ini")
    
    def generate_inventory(self, config: Dict, vm_ips: Dict) -> str:
        """Generate Ansible inventory dynamically based on configuration"""
        
        inventory_lines = []
        
        # Management servers section
        inventory_lines.append("[management]")
        
        if config.get('ha_mode'):
            # HA Mode - 3 management servers
            for idx, ip in enumerate(config.get('ha_mgmt_ips', []), 1):
                vm_name = f"cloudstack-management-{idx}"
                inventory_lines.append(
                    f"{vm_name} ansible_host={ip} ansible_user=cloudstack"
                )
        else:
            # Standalone mode - single management server
            mgmt_ip = config.get('mgmt_ip', '192.168.1.10')
            inventory_lines.append(
                f"cloudstack-management-1 ansible_host={mgmt_ip} ansible_user=cloudstack"
            )
        
        inventory_lines.append("")
        
        # Database servers section
        inventory_lines.append("[database]")
        
        # Database host from config
        db_mode = config.get('db_mode', 'auto')
        
        if db_mode == 'auto':
            # Use separate MySQL VM(s)
            if config.get('ha_mode'):
                # In HA mode, use dedicated MySQL IPs
                mysql_ips = config.get('ha_mysql_ips', [])
                if mysql_ips:
                    for idx, ip in enumerate(mysql_ips, 1):
                        inventory_lines.append(
                            f"cloudstack-mysql-{idx} ansible_host={ip} ansible_user=cloudstack"
                        )
                else:
                    # Fallback to storage IPs if MySQL IPs not configured
                    mysql_ip = resolve_mysql_ip(config)
                    inventory_lines.append(
                        f"cloudstack-mysql-1 ansible_host={mysql_ip} ansible_user=cloudstack"
                    )
            else:
                # Standalone mode - resolve MySQL IP using standard fallback chain
                mysql_ip = resolve_mysql_ip(config)
                inventory_lines.append(
                    f"cloudstack-mysql-1 ansible_host={mysql_ip} ansible_user=cloudstack"
                )
        else:
            # External database
            db_host = config.get('db_host', 'localhost')
            inventory_lines.append(
                f"external-mysql ansible_host={db_host} ansible_user=cloudstack"
            )
        
        inventory_lines.append("")
        
        # NFS server section (if configured)
        nfs_server = config.get('nfs_server')
        if nfs_server:
            inventory_lines.append("[nfs]")
            inventory_lines.append(
                f"nfs-server ansible_host={nfs_server} ansible_user=cloudstack"
            )
            inventory_lines.append("")
        
        # HAProxy section (HA mode only)
        if config.get('ha_mode'):
            ha_haproxy_ips = config.get('ha_haproxy_ips', [])
            if ha_haproxy_ips:
                inventory_lines.append("[haproxy]")
                for idx, ip in enumerate(ha_haproxy_ips, 1):
                    inventory_lines.append(
                        f"haproxy-{idx} ansible_host={ip} ansible_user=cloudstack"
                    )
                inventory_lines.append("")
        
        # Global variables
        inventory_lines.append("[all:vars]")
        inventory_lines.append("ansible_python_interpreter=/usr/bin/python3")
        inventory_lines.append("ansible_ssh_common_args='-o StrictHostKeyChecking=accept-new -o UserKnownHostsFile=/var/lib/vcontroller/credentials/known_hosts'")
        
        # Use generated SSH key
        ssh_key_path = get_ssh_private_key_path()
        inventory_lines.append(f"ansible_ssh_private_key_file={ssh_key_path}")
        
        # HA specific variables
        if config.get('ha_mode'):
            inventory_lines.append("ha_mode=true")
            inventory_lines.append(f"ha_vip={config.get('ha_vip', 'N/A')}")
            ha_haproxy_ips = config.get('ha_haproxy_ips', [])
            if ha_haproxy_ips:
                inventory_lines.append(f"ha_haproxy_ips={','.join(ha_haproxy_ips)}")
            inventory_lines.append(f"cluster_name={config.get('cluster_name', 'cloudstack')}")
        else:
            inventory_lines.append("ha_mode=false")
        
        inventory_lines.append(f"cloudstack_cluster={config.get('cluster_name', 'cloudstack')}")
        
        inventory_content = '\n'.join(inventory_lines)
        
        # Write inventory file
        os.makedirs(self.playbook_dir, exist_ok=True)
        with open(self.inventory_path, 'w') as f:
            f.write(inventory_content)
        
        log(f"Generated Ansible inventory: {self.inventory_path}")
        log(f"Inventory content:\n{inventory_content}")
        
        return self.inventory_path
    
    def run_playbook(self, playbook_name: str, extra_vars: Dict = None) -> bool:
        """Run an Ansible playbook"""
        playbook_path = os.path.join(self.playbook_dir, playbook_name)
        
        if not os.path.exists(playbook_path):
            log(f"Playbook not found: {playbook_path}")
            return False
        
        cmd = [
            'ansible-playbook',
            '-i', self.inventory_path,
            playbook_path
        ]
        
        # Write extra variables to a temp file to avoid exposing secrets in process listings
        tmp_file_path = None
        if extra_vars:
            os.makedirs(EXTRA_VARS_TMP_DIR, exist_ok=True)
            tmp_file_path = os.path.join(EXTRA_VARS_TMP_DIR, f"extra_vars_{secrets.token_hex(8)}.json")
            fd = os.open(tmp_file_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                with os.fdopen(fd, 'w') as f:
                    json.dump(extra_vars, f)
            except Exception:
                os.close(fd)
                raise
            cmd.extend(['-e', f'@{tmp_file_path}'])
        
        log(f"Running playbook: {' '.join(cmd)}")
        
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                check=True
            )
            log(f"Playbook output:\n{result.stdout}")
            return True
        except subprocess.CalledProcessError as e:
            log(f"Playbook failed (stdout):\n{e.stdout}")
            log(f"Playbook failed (stderr):\n{e.stderr}")
            return False
        finally:
            if tmp_file_path and os.path.exists(tmp_file_path):
                os.unlink(tmp_file_path)
    
    def configure_mysql(self, config: Dict) -> bool:
        """Configure MySQL database server"""
        log("Configuring MySQL database server...")
        
        # Get generated MySQL credentials
        mysql_creds = get_mysql_credentials('cloudstack-mysql')
        
        extra_vars = {
            'mysql_root_password': mysql_creds['root_password'],
            'mysql_cloud_password': mysql_creds['cloud_password'],
            'ha_mode': str(config.get('ha_mode', False)).lower(),
            'vm_hosts_entries': _build_hosts_entries(config).split('\n'),
        }
        
        # Pass HA-specific variables for Group Replication
        if config.get('ha_mode'):
            ha_mysql_ips = config.get('ha_mysql_ips', [])
            extra_vars['ha_mysql_ips'] = ha_mysql_ips
        
        return self.run_playbook('mysql-server.yml', extra_vars)
    
    def configure_management_servers(self, config: Dict) -> bool:
        """Configure CloudStack management server(s)"""
        log("Configuring CloudStack management server(s)...")
        
        # Get MySQL host
        db_mode = config.get('db_mode', 'auto')
        
        if db_mode == 'auto':
            if config.get('ha_mode'):
                # HA mode: management servers connect to MySQL through the
                # VIP so HAProxy can load-balance and failover transparently.
                mysql_host = config.get('ha_vip', '') or resolve_mysql_ip(config)
            else:
                # Standalone mode - resolve MySQL IP using standard fallback chain
                mysql_host = resolve_mysql_ip(config)
        else:
            # External database
            mysql_host = config.get('db_host', 'localhost')
        
        # Get MySQL credentials
        mysql_creds = get_mysql_credentials('cloudstack-mysql')
        
        # Get Ceph monitor IP based on storage network configuration
        if config.get('storage_separate'):
            # Use storage network IP for Ceph monitor
            ceph_mon_ip = config.get('storage_ip')
            log(f"Ceph will use storage network IP: {ceph_mon_ip}")
        else:
            # Use management network IP (host IP)
            ceph_mon_ip = config.get('host_ip')
            log(f"Ceph will use management network IP: {ceph_mon_ip}")
        
        extra_vars = {
            'mysql_host': mysql_host,
            'mysql_root_password': mysql_creds['root_password'],
            'mysql_cloud_password': mysql_creds['cloud_password'],
            'ha_mode': str(config.get('ha_mode', False)).lower(),
            'storage_backend': config.get('storage_backend', 'ceph'),
            'ceph_mon_ip': ceph_mon_ip,
            'nfs_server_ip': config.get('nfs_server_ip', ''),
            'nfs_primary_path': config.get('nfs_primary_path', '/export/primary'),
            'nfs_secondary_path': config.get('nfs_secondary_path', '/export/secondary'),
            'nfs_system_reserved_path': config.get('nfs_system_reserved_path', '/export/system_reserved'),
            'vm_hosts_entries': _build_hosts_entries(config).split('\n'),
        }
        
        return self.run_playbook('management-server.yml', extra_vars)
    
    def get_vm_ips_from_config(self, config: Dict) -> Dict:
        """Extract VM IPs from configuration"""
        vm_ips = {}
        
        if config.get('ha_mode'):
            # HA mode
            for idx, ip in enumerate(config.get('ha_mgmt_ips', []), 1):
                vm_ips[f'cloudstack-management-{idx}'] = ip
            
            # MySQL on dedicated IPs
            mysql_ips = config.get('ha_mysql_ips', [])
            if mysql_ips:
                for idx, ip in enumerate(mysql_ips, 1):
                    vm_ips[f'cloudstack-mysql-{idx}'] = ip
            else:
                # Fallback using resolve_mysql_ip
                vm_ips['cloudstack-mysql-1'] = resolve_mysql_ip(config)
            
            # HAProxy nodes
            for idx, ip in enumerate(config.get('ha_haproxy_ips', []), 1):
                vm_ips[f'haproxy-{idx}'] = ip
        else:
            # Standalone mode
            mgmt_ip = config.get('mgmt_ip', '192.168.1.10')
            vm_ips['cloudstack-management-1'] = mgmt_ip
            
            # MySQL IP - resolve using standard fallback chain
            vm_ips['cloudstack-mysql-1'] = resolve_mysql_ip(config)
        
        return vm_ips

    def run_playbook_with_inventory(self, playbook_name: str, inventory_path: str, extra_vars: Dict = None) -> bool:
        """Run an Ansible playbook with custom inventory"""
        playbook_path = os.path.join(self.playbook_dir, playbook_name)
        
        if not os.path.exists(playbook_path):
            log(f"Playbook not found: {playbook_path}")
            return False
        
        cmd = [
            'ansible-playbook',
            '-i', inventory_path,
            playbook_path
        ]
        
        # Write extra variables to a temp file to avoid exposing secrets in process listings
        tmp_file_path = None
        if extra_vars:
            os.makedirs(EXTRA_VARS_TMP_DIR, exist_ok=True)
            tmp_file_path = os.path.join(EXTRA_VARS_TMP_DIR, f"extra_vars_{secrets.token_hex(8)}.json")
            fd = os.open(tmp_file_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                with os.fdopen(fd, 'w') as f:
                    json.dump(extra_vars, f)
            except Exception:
                os.close(fd)
                raise
            cmd.extend(['-e', f'@{tmp_file_path}'])
        
        log(f"Running playbook: {' '.join(cmd)}")
        
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                check=True
            )
            log(f"Playbook output:\n{result.stdout}")
            return True
        except subprocess.CalledProcessError as e:
            log(f"Playbook failed (stdout):\n{e.stdout}")
            log(f"Playbook failed (stderr):\n{e.stderr}")
            return False
        finally:
            if tmp_file_path and os.path.exists(tmp_file_path):
                os.unlink(tmp_file_path)
