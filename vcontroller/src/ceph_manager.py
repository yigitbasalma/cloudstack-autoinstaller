"""
Ceph cluster management and automatic expansion
"""

import subprocess
import logging
import json
import time
from typing import List, Dict, Optional


class CephManager:
    """Manage Ceph cluster operations"""
    
    def __init__(self):
        self.expanding = False
        self.client_name = "client.cloudstack"
        self.primary_pool = "cloudstack-primary"
        self.secondary_fs = "cloudstack-secondary"
        self.keyring_path = "/etc/ceph/ceph.client.cloudstack.keyring"
    
    def is_ceph_available(self) -> bool:
        """Check if Ceph cluster is available"""
        try:
            result = subprocess.run(
                ['ceph', 'status'],
                capture_output=True,
                timeout=5
            )
            return result.returncode == 0
        except Exception:
            return False
    
    def get_cluster_nodes(self) -> List[str]:
        """Get all nodes currently in Ceph cluster"""
        try:
            result = subprocess.run(
                ['ceph', 'orch', 'host', 'ls', '--format', 'json'],
                capture_output=True,
                text=True,
                timeout=10
            )
            
            if result.returncode == 0:
                hosts = json.loads(result.stdout)
                return [host.get('addr', '') for host in hosts if host.get('addr')]
        except Exception as e:
            logging.error(f"Error getting cluster nodes: {e}")
        
        return []
    
    def is_node_in_cluster(self, node_ip: str) -> bool:
        """Check if node is already in Ceph cluster (query Ceph directly)"""
        cluster_nodes = self.get_cluster_nodes()
        return node_ip in cluster_nodes
    
    def get_cluster_size(self) -> int:
        """Get current number of nodes in Ceph cluster"""
        return len(self.get_cluster_nodes())
    
    def _resolve_remote_hostname(self, node_ip: str) -> Optional[str]:
        """SSH into a node and return its actual system hostname.

        Uses the vcontroller SSH key for authentication.

        Returns:
            The remote hostname string, or None on failure.
        """
        ssh_key = "/var/lib/vcontroller/credentials/vcontroller_rsa"
        try:
            result = subprocess.run(
                ['ssh', '-o', 'StrictHostKeyChecking=no',
                 '-o', 'UserKnownHostsFile=/dev/null',
                 '-o', 'ConnectTimeout=10',
                 '-i', ssh_key,
                 f'root@{node_ip}', 'hostname'],
                capture_output=True, text=True, timeout=15,
            )
            if result.returncode == 0:
                remote_hostname = result.stdout.strip()
                logging.info(f"Resolved remote hostname for {node_ip}: {remote_hostname}")
                return remote_hostname
            else:
                logging.warning(f"Failed to resolve hostname for {node_ip}: {result.stderr}")
                return None
        except Exception as e:
            logging.warning(f"SSH to {node_ip} for hostname resolution failed: {e}")
            return None

    def add_node_to_cluster(self, node_ip: str, hostname: Optional[str] = None,
                           osd_disks: Optional[List[str]] = None) -> bool:
        """Add a new node to Ceph cluster and optionally provision its OSD disks.

        Args:
            node_ip: IP address of the node to add.
            hostname: Optional hostname hint.  The actual system hostname is
                always resolved via SSH because cephadm validates it.
            osd_disks: List of disk device paths (e.g. ['/dev/sdb']) to add as OSDs.
        """
        
        if self.is_node_in_cluster(node_ip):
            logging.info(f"Node {node_ip} already in Ceph cluster")
            if osd_disks:
                # Resolve hostname for ceph orch commands
                real_hostname = self._resolve_remote_hostname(node_ip)
                if real_hostname:
                    self.add_osds(real_hostname, osd_disks)
                else:
                    logging.warning(f"Cannot resolve hostname for {node_ip}, trying with IP")
                    self.add_osds(node_ip, osd_disks)
            return True
        
        if self.expanding:
            logging.warning(f"Ceph expansion already in progress, skipping {node_ip}")
            return False
        
        self.expanding = True
        
        try:
            logging.info(f"Adding node {node_ip} to Ceph cluster...")
            
            # cephadm SSHes into the node and verifies that the system
            # hostname matches the name argument.  We must resolve the
            # real hostname from the remote node to avoid mismatch errors.
            real_hostname = self._resolve_remote_hostname(node_ip)
            if not real_hostname:
                logging.error(f"Cannot resolve hostname for {node_ip}, aborting Ceph host add")
                return False

            cmd = ['ceph', 'orch', 'host', 'add', real_hostname, node_ip]
            
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=60
            )
            
            if result.returncode != 0:
                if 'already exists' in result.stderr.lower():
                    logging.info(f"Node {node_ip} already exists in cluster")
                else:
                    logging.error(f"Failed to add node: {result.stderr}")
                    return False
            else:
                logging.info(f"✓ Node {node_ip} ({real_hostname}) added to Ceph cluster")
            
            # Label as OSD node (use the Ceph host name, not IP)
            subprocess.run(
                ['ceph', 'orch', 'host', 'label', 'add', real_hostname, 'osd'],
                capture_output=True,
                timeout=30
            )
            
            # Wait for node to join
            time.sleep(10)
            
            # Add OSD disks if provided (use Ceph host name, not IP)
            if osd_disks:
                self.add_osds(real_hostname, osd_disks)
            
            # Deploy MON and MDS on the new node for redundancy
            self._deploy_mon(real_hostname)
            self._deploy_mds(real_hostname)

            # Check if we should increase replication
            cluster_size = self.get_cluster_size()
            if cluster_size >= 3:
                self._increase_replication()
            
            return True
            
        except Exception as e:
            logging.error(f"Error adding node to Ceph cluster: {e}", exc_info=True)
            return False
        finally:
            self.expanding = False

    def add_osds(self, host: str, osd_disks: List[str]) -> bool:
        """Add OSD disks for a node that is already in the Ceph cluster.

        Args:
            host: Ceph host name (as registered with ``ceph orch host add``).
                  Must be the hostname, not the IP address.
            osd_disks: List of disk device paths (e.g. ['/dev/sdb', '/dev/sdc']).

        Returns:
            True if at least one OSD was added successfully.
        """
        if not osd_disks:
            logging.warning("No OSD disks provided, skipping")
            return True

        logging.info(f"Adding {len(osd_disks)} OSD disk(s) on {host}: {osd_disks}")
        success_count = 0

        for disk in osd_disks:
            try:
                result = subprocess.run(
                    ['ceph', 'orch', 'daemon', 'add', 'osd', f'{host}:{disk}'],
                    capture_output=True,
                    text=True,
                    timeout=120
                )
                if result.returncode == 0:
                    logging.info(f"✓ OSD added: {host}:{disk}")
                    success_count += 1
                else:
                    if 'already' in result.stderr.lower():
                        logging.info(f"OSD already exists: {host}:{disk}")
                        success_count += 1
                    else:
                        logging.error(f"Failed to add OSD {host}:{disk}: {result.stderr}")
            except Exception as e:
                logging.error(f"Error adding OSD {host}:{disk}: {e}")

        if success_count > 0:
            logging.info(f"✓ {success_count}/{len(osd_disks)} OSDs added on {host}")
            # Wait for OSDs to come up
            time.sleep(15)
            return True
        else:
            logging.error(f"Failed to add any OSDs on {host}")
            return False

    def _deploy_mon(self, hostname: str):
        """Add a Ceph MON daemon to the given host.

        Labels the host with 'mon' and updates the MON placement to
        include all labelled hosts.  Best-effort — failures are logged
        but do not block the node-add flow.
        """
        try:
            subprocess.run(
                ['ceph', 'orch', 'host', 'label', 'add', hostname, 'mon'],
                capture_output=True, text=True, timeout=30,
            )
            result = subprocess.run(
                ['ceph', 'orch', 'apply', 'mon', 'label:mon'],
                capture_output=True, text=True, timeout=60,
            )
            if result.returncode == 0:
                logging.info(f"✓ MON scheduled on {hostname}")
            else:
                logging.warning(f"Failed to apply MON on {hostname}: {result.stderr}")
        except Exception as e:
            logging.warning(f"Error deploying MON on {hostname}: {e}")

    def _deploy_mds(self, hostname: str):
        """Add a Ceph MDS daemon to the given host.

        Labels the host with 'mds' and updates the MDS placement to
        include all labelled hosts.  Best-effort — failures are logged
        but do not block the node-add flow.
        """
        try:
            subprocess.run(
                ['ceph', 'orch', 'host', 'label', 'add', hostname, 'mds'],
                capture_output=True, text=True, timeout=30,
            )
            # Get the CephFS filesystem name
            result = subprocess.run(
                ['ceph', 'fs', 'ls', '--format=json'],
                capture_output=True, text=True, timeout=15,
            )
            fs_name = 'cephfs'
            if result.returncode == 0 and result.stdout.strip():
                import json
                fs_list = json.loads(result.stdout)
                if fs_list:
                    fs_name = fs_list[0].get('name', 'cephfs')

            result = subprocess.run(
                ['ceph', 'orch', 'apply', 'mds', fs_name, 'label:mds'],
                capture_output=True, text=True, timeout=60,
            )
            if result.returncode == 0:
                logging.info(f"✓ MDS ({fs_name}) scheduled on {hostname}")
            else:
                logging.warning(f"Failed to apply MDS on {hostname}: {result.stderr}")
        except Exception as e:
            logging.warning(f"Error deploying MDS on {hostname}: {e}")

    def _increase_replication(self):
        """Increase replication to 3 when we have 3+ nodes"""
        try:
            logging.info("Cluster has 3+ nodes, increasing replication to 3...")
            
            pools = [self.primary_pool, 'cephfs_metadata', 'cephfs_data']
            
            for pool in pools:
                # Check current size
                result = subprocess.run(
                    ['ceph', 'osd', 'pool', 'get', pool, 'size'],
                    capture_output=True,
                    text=True,
                    timeout=10
                )
                
                if result.returncode == 0 and 'size: 2' in result.stdout:
                    # Increase to 3
                    subprocess.run(
                        ['ceph', 'osd', 'pool', 'set', pool, 'size', '3'],
                        capture_output=True,
                        timeout=30
                    )
                    subprocess.run(
                        ['ceph', 'osd', 'pool', 'set', pool, 'min_size', '2'],
                        capture_output=True,
                        timeout=30
                    )
                    logging.info(f"✓ Increased replication for pool: {pool}")
            
            logging.info("✓ Replication increased to 3 (min_size=2)")
            
        except Exception as e:
            logging.error(f"Error increasing replication: {e}")
    
    def remove_node_from_cluster(self, node_ip: str) -> bool:
        """Remove a node from Ceph cluster (graceful drain)"""
        
        if not self.is_node_in_cluster(node_ip):
            logging.info(f"Node {node_ip} not in Ceph cluster")
            return True
        
        try:
            logging.info(f"Removing node {node_ip} from Ceph cluster...")
            
            # Drain OSDs first (graceful)
            logging.info("Draining OSDs from node...")
            subprocess.run(
                ['ceph', 'orch', 'host', 'drain', node_ip],
                capture_output=True,
                timeout=300  # 5 minutes for drain
            )
            
            # Wait for drain to complete
            time.sleep(30)
            
            # Remove host
            result = subprocess.run(
                ['ceph', 'orch', 'host', 'rm', node_ip],
                capture_output=True,
                text=True,
                timeout=60
            )
            
            if result.returncode == 0:
                logging.info(f"✓ Node {node_ip} removed from Ceph cluster")
                
                # Check if we should decrease replication
                cluster_size = self.get_cluster_size()
                if cluster_size < 3:
                    self._decrease_replication()
                
                return True
            else:
                logging.error(f"Failed to remove node: {result.stderr}")
                return False
                
        except Exception as e:
            logging.error(f"Error removing node from Ceph cluster: {e}", exc_info=True)
            return False
    
    def _decrease_replication(self):
        """Decrease replication to 2 when we have less than 3 nodes"""
        try:
            logging.info("Cluster has <3 nodes, decreasing replication to 2...")
            
            pools = [self.primary_pool, 'cephfs_metadata', 'cephfs_data']
            
            for pool in pools:
                subprocess.run(
                    ['ceph', 'osd', 'pool', 'set', pool, 'size', '2'],
                    capture_output=True,
                    timeout=30
                )
                subprocess.run(
                    ['ceph', 'osd', 'pool', 'set', pool, 'min_size', '1'],
                    capture_output=True,
                    timeout=30
                )
                logging.info(f"✓ Decreased replication for pool: {pool}")
            
            logging.info("✓ Replication decreased to 2 (min_size=1)")
            
        except Exception as e:
            logging.error(f"Error decreasing replication: {e}")
    
    def get_cluster_status(self) -> Dict:
        """Get Ceph cluster status"""
        try:
            result = subprocess.run(
                ['ceph', 'status', '--format', 'json'],
                capture_output=True,
                text=True,
                timeout=10
            )
            
            if result.returncode == 0:
                return json.loads(result.stdout)
        except Exception as e:
            logging.error(f"Error getting cluster status: {e}")
        
        return {}
    
    def get_cluster_health(self) -> str:
        """Get Ceph cluster health status"""
        try:
            result = subprocess.run(
                ['ceph', 'health'],
                capture_output=True,
                text=True,
                timeout=10
            )
            
            if result.returncode == 0:
                return result.stdout.strip()
        except Exception as e:
            logging.error(f"Error getting cluster health: {e}")
        
        return "UNKNOWN"

