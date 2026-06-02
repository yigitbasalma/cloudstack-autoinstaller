"""
Ceph cluster join logic and config fetching.

Extracted from VController.join_ceph_cluster, deploy_ceph, and
_fetch_ceph_config (Requirement 1.3).
"""

import json
import logging
import os

from .ansible_manager import AnsibleManager
from .ceph_manager import CephManager


class CephJoiner:
    """Handle Ceph cluster deployment, joining, and config fetching.

    Accepts a ``CephManager`` instance as a constructor dependency
    so the class can be tested and composed independently of the
    monolithic ``VController``.
    """

    def __init__(self, ceph_manager: CephManager):
        self.ceph_manager = ceph_manager

    def deploy_ceph(self, config: dict, ansible_manager: AnsibleManager) -> bool:
        """Deploy Ceph storage cluster.

        Extracted from ``VController.deploy_ceph``.

        Args:
            config: The cluster configuration dictionary.
            ansible_manager: AnsibleManager used to run the Ceph playbook.

        Returns:
            True on success, False on failure.
        """
        logging.info("Deploying Ceph storage cluster...")

        try:
            # Check if OSDs are configured
            ceph_osd_disks = config.get('ceph_osd_disks', [])
            if not ceph_osd_disks:
                logging.warning("No Ceph OSD disks configured, skipping Ceph deployment")
                return False

            # Prepare extra vars
            extra_vars = {
                'ceph_public_network': config.get('ceph_public_network', '192.168.1.0/24'),
                'ceph_osd_disks': ceph_osd_disks
            }

            # Set Ceph monitor IP based on storage network configuration
            if config.get('storage_separate'):
                # Use storage network IP for Ceph monitor
                extra_vars['ceph_mon_ip'] = config.get('storage_ip')
                logging.info(f"Ceph will use storage network IP: {extra_vars['ceph_mon_ip']}")
            else:
                # Use management network IP
                extra_vars['ceph_mon_ip'] = config.get('host_ip')
                logging.info(f"Ceph will use management network IP: {extra_vars['ceph_mon_ip']}")

            # Run Ceph playbook
            success = ansible_manager.run_playbook('ceph-storage.yml', extra_vars)

            if success:
                logging.info("✓ Ceph storage cluster deployed successfully")
                return True
            else:
                logging.error("✗ Failed to deploy Ceph storage cluster")
                return False

        except Exception as e:
            logging.error(f"Error deploying Ceph: {e}", exc_info=True)
            return False

    def join_ceph_cluster(self, config: dict) -> bool:
        """Add this node's OSD disks to an existing Ceph cluster.

        Uses mgmt_server to contact the existing Ceph monitor.
        Fetches Ceph config from management node before running any ceph commands.
        Cleans disks, checks if node is already in the cluster, then adds host + OSDs.

        Extracted from ``VController.join_ceph_cluster``.

        Args:
            config: The cluster configuration dictionary.

        Returns:
            True on success, False on failure.
        """
        # Check if ceph_osd_disks is configured — skip with warning if empty
        ceph_osd_disks = config.get('ceph_osd_disks', [])
        if not ceph_osd_disks:
            logging.warning("No Ceph OSD disks configured, skipping Ceph join")
            return True

        # Use coordinator_ip to contact the Cluster API on the coordinator node.
        # Fall back to mgmt_server for backward compatibility.
        coordinator_ip = config.get('coordinator_ip', '') or config.get('mgmt_server', '')
        if not coordinator_ip:
            logging.error("No coordinator_ip configured, cannot join Ceph cluster")
            return False

        node_ip = config.get('host_ip', '').split('/')[0]
        hostname = config.get('hostname', '')

        # When a separate storage network is configured, Ceph must use the
        # storage IP so all Ceph traffic stays on the dedicated network.
        if config.get('storage_separate') and config.get('storage_ip'):
            node_ip = config['storage_ip'].split('/')[0]
            logging.info(f"Using storage network IP for Ceph: {node_ip}")

        logging.info(f"Joining Ceph cluster via coordinator at {coordinator_ip}")
        logging.info(f"Node IP: {node_ip}, hostname: {hostname}")
        logging.info(f"OSD disks to add: {ceph_osd_disks}")

        # Fetch Ceph config from coordinator node before any ceph commands
        if not self._fetch_ceph_config(coordinator_ip):
            logging.error("Failed to fetch Ceph config from coordinator node")
            return False

        try:
            # Check if already a member using ceph_manager
            if self.ceph_manager.is_node_in_cluster(node_ip):
                logging.info(f"Node {node_ip} already in Ceph cluster, adding OSDs if needed")
                # Resolve hostname — ceph orch commands need the host name, not IP
                real_hostname = self.ceph_manager._resolve_remote_hostname(node_ip)
                osd_host = real_hostname if real_hostname else node_ip
                self.ceph_manager.add_osds(osd_host, ceph_osd_disks)
                return True

            # Add node to existing cluster with OSD disks
            if self.ceph_manager.add_node_to_cluster(node_ip, hostname, osd_disks=ceph_osd_disks):
                logging.info(f"✓ Node {node_ip} added to Ceph cluster with {len(ceph_osd_disks)} OSD(s)")

                # Log cluster status after successful join
                cluster_size = self.ceph_manager.get_cluster_size()
                health = self.ceph_manager.get_cluster_health()
                logging.info(f"Ceph cluster: {cluster_size} nodes, health: {health}")
                return True
            else:
                logging.error(f"Failed to add node {node_ip} to Ceph cluster via {coordinator_ip}")
                return False
        except Exception as e:
            logging.error(f"Error joining Ceph cluster: {e}", exc_info=True)
            return False

    def _fetch_ceph_config(self, mgmt_server: str, port: int = 8199) -> bool:
        """Fetch Ceph config, keyring, and public key from the management node's Cluster API.

        Writes /etc/ceph/ceph.conf, /etc/ceph/ceph.client.admin.keyring,
        and /etc/ceph/ceph.pub.  The ceph.pub public key is also installed
        into root's authorized_keys so that ``ceph orch`` (cephadm) can SSH
        into this node to deploy daemons.

        Args:
            mgmt_server: IP or hostname of the management node.
            port: Port of the Cluster API (default 8199).

        Returns:
            True on success, False on failure.
        """
        import urllib.request
        import urllib.error

        url = f"http://{mgmt_server}:{port}/api/v1/ceph-config"
        logging.info(f"Fetching Ceph config from {url}")

        try:
            req = urllib.request.Request(url)
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, urllib.error.HTTPError, OSError) as exc:
            logging.error(f"Failed to fetch Ceph config from management node: {exc}")
            return False

        ceph_conf = data.get("ceph_conf", "")
        ceph_keyring = data.get("ceph_keyring", "")
        ceph_pub = data.get("ceph_pub", "")

        if not ceph_conf:
            logging.error("Management node returned empty Ceph config")
            return False

        try:
            os.makedirs("/etc/ceph", exist_ok=True)

            with open("/etc/ceph/ceph.conf", "w") as f:
                f.write(ceph_conf)
            os.chmod("/etc/ceph/ceph.conf", 0o644)
            logging.info("✓ Wrote /etc/ceph/ceph.conf")

            if ceph_keyring:
                with open("/etc/ceph/ceph.client.admin.keyring", "w") as f:
                    f.write(ceph_keyring)
                os.chmod("/etc/ceph/ceph.client.admin.keyring", 0o600)
                logging.info("✓ Wrote /etc/ceph/ceph.client.admin.keyring")

            # Write ceph.pub and install into authorized_keys so cephadm
            # can SSH into this node for daemon deployment.
            if ceph_pub:
                ceph_pub = ceph_pub.strip()
                with open("/etc/ceph/ceph.pub", "w") as f:
                    f.write(ceph_pub + "\n")
                os.chmod("/etc/ceph/ceph.pub", 0o644)
                logging.info("✓ Wrote /etc/ceph/ceph.pub")

                self._install_ceph_pub_key(ceph_pub)
            else:
                logging.warning("No ceph_pub key returned by management node")

            return True
        except OSError as exc:
            logging.error(f"Failed to write Ceph config files: {exc}")
            return False

    @staticmethod
    def _install_ceph_pub_key(ceph_pub: str):
        """Add the Ceph public key to root's authorized_keys if not already present."""
        auth_keys_path = os.path.expanduser("~root/.ssh/authorized_keys")
        try:
            os.makedirs(os.path.dirname(auth_keys_path), mode=0o700, exist_ok=True)

            # Check if already present
            existing = ""
            if os.path.exists(auth_keys_path):
                with open(auth_keys_path, "r") as f:
                    existing = f.read()

            if ceph_pub in existing:
                logging.info("Ceph public key already in authorized_keys")
                return

            with open(auth_keys_path, "a") as f:
                f.write(ceph_pub + "\n")
            os.chmod(auth_keys_path, 0o600)
            logging.info("✓ Ceph public key added to root authorized_keys")
        except OSError as exc:
            logging.error(f"Failed to install ceph.pub into authorized_keys: {exc}")
