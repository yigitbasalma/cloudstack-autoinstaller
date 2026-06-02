"""
Cluster API module for exposing cluster topology via HTTP.

Provides a lightweight HTTP server that serves cluster-wide topology
configuration to new hypervisor nodes joining the cluster.
"""

import json
import logging
import os
import time
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler

from src.config import load_config
from src.ha_config_sync import compute_config_version
from src import audit_logger


logger = logging.getLogger(__name__)

KNOWN_HOSTS_PATH = "/var/lib/vcontroller/credentials/known_hosts"

# Endpoints that new (not-yet-joined) nodes need to access.
# These are NOT protected by the known_hosts allowlist.
_PUBLIC_ENDPOINTS = frozenset({
    "/api/v1/cluster-config",
})


def _load_allowed_ips() -> set:
    """Parse known_hosts and return the set of known host IPs.

    known_hosts lines look like:
        192.168.1.30 ssh-ed25519 AAAA...
        |1|base64...|base64... ssh-rsa AAAA...   (hashed format)

    We only extract plain IP addresses (not hashed entries).
    """
    allowed = set()
    try:
        if not os.path.exists(KNOWN_HOSTS_PATH):
            return allowed
        with open(KNOWN_HOSTS_PATH, "r") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                # Skip hashed entries (start with |1|)
                if line.startswith("|"):
                    continue
                host_part = line.split()[0]
                # host_part can be "ip", "ip,ip", or "[ip]:port"
                for host in host_part.split(","):
                    host = host.strip("[]").split(":")[0]
                    if host and not host.startswith("|"):
                        allowed.add(host)
    except Exception as e:
        logger.warning("Failed to load known_hosts for IP allowlist: %s", e)
    return allowed


class ClusterAPI:
    """Lightweight HTTP API for exposing cluster topology."""

    def __init__(self, host: str = "0.0.0.0", port: int = 8199, vm_placement_registry=None, cluster_coordinator=None):
        """Initialize with bind address and port.

        Args:
            host: Bind address for the HTTP server.
            port: Port number for the HTTP server.
            vm_placement_registry: Optional VMPlacementRegistry instance for
                serving VM placement data via the /api/v1/vm-placement endpoint.
            cluster_coordinator: Optional ClusterCoordinator instance for
                serving follower node data via the /api/v1/follower-nodes endpoint.
        """
        self.host = host
        self.port = port
        self.vm_placement_registry = vm_placement_registry
        self.cluster_coordinator = cluster_coordinator
        self._server = None
        self._thread = None

        # Capture reference to the API instance for the handler
        api_instance = self

        class _Handler(BaseHTTPRequestHandler):
            """HTTP request handler for cluster topology endpoint."""

            def do_GET(self):
                # Restrict access to cluster members only.
                # IPs in known_hosts are hosts we've SSH'd to — i.e. cluster nodes.
                # Public endpoints (cluster-config) are exempt so new nodes can join.
                if self.path not in _PUBLIC_ENDPOINTS:
                    client_ip = self.client_address[0]
                    allowed = _load_allowed_ips()
                    # Also allow localhost and the coordinator itself
                    allowed.update({"127.0.0.1", "::1"})
                    if allowed and client_ip not in allowed:
                        logger.warning(
                            "ClusterAPI: rejected request from %s to %s (not in known_hosts)",
                            client_ip, self.path,
                        )
                        self.send_response(403)
                        body = json.dumps({"error": "Forbidden"}).encode("utf-8")
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return

                if self.path == "/api/v1/cluster-config":
                    try:
                        topology = api_instance._build_topology_response()
                        body = json.dumps(topology).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    except ConfigNotAvailableError:
                        body = json.dumps({"error": "Configuration not available"}).encode("utf-8")
                        self.send_response(503)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                elif self.path == "/api/v1/ceph-config":
                    try:
                        ceph_data = api_instance._build_ceph_config_response()
                        body = json.dumps(ceph_data).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    except ConfigNotAvailableError:
                        body = json.dumps({"error": "Ceph configuration not available"}).encode("utf-8")
                        self.send_response(503)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                elif self.path == "/api/v1/ha-status":
                    try:
                        ha_status = api_instance._build_ha_status_response()
                        body = json.dumps(ha_status).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    except ConfigNotAvailableError:
                        body = json.dumps({"error": "Configuration not available"}).encode("utf-8")
                        self.send_response(503)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                elif self.path == "/api/v1/ha-config":
                    try:
                        ha_config = api_instance._build_ha_config_response()
                        body = json.dumps(ha_config).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    except ConfigNotAvailableError:
                        body = json.dumps({"error": "HA configuration not available"}).encode("utf-8")
                        self.send_response(503)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                elif self.path == "/api/v1/vm-placement":
                    vm_placement = api_instance._build_vm_placement_response()
                    body = json.dumps(vm_placement).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path == "/api/v1/follower-nodes":
                    follower_nodes = api_instance._build_follower_nodes_response()
                    body = json.dumps(follower_nodes).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, format, *args):
                """Route request logs through the module logger."""
                logger.debug(format, *args)

        self._handler_class = _Handler

    def start(self):
        """Start the HTTP server in a daemon thread."""
        self._server = HTTPServer((self.host, self.port), self._handler_class)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        logger.info("ClusterAPI started on %s:%d", self.host, self.port)

    def stop(self):
        """Stop the HTTP server."""
        if self._server:
            self._server.shutdown()
            logger.info("ClusterAPI stopped")

    def _build_topology_response(self) -> dict:
        """Read config.yaml and extract cluster topology fields.

        Returns the fields that a joining node needs to configure
        itself correctly (network, storage, HA, DNS).

        Raises:
            ConfigNotAvailableError: If the config file is missing or unreadable.
        """
        config = load_config()
        if config is None:
            raise ConfigNotAvailableError("Configuration not available")

        # Management server IP(s): the VM IP(s), not the host IP.
        # Standalone: mgmt_ip (string), HA: ha_mgmt_ips (list)
        response = {
            "version": 1,
            "cluster_name": config.get("cluster_name", ""),
            "domain": config.get("domain", "cloud.local"),
            "storage_separate": config.get("storage_separate", False),
            "mgmt_bond": config.get("mgmt_bond", False),
            "storage_bond": config.get("storage_bond", False),
            "bond_mode": config.get("bond_mode", ""),
            "mgmt_bridge_name": config.get("mgmt_bridge_name", "mgmtbr0"),
            "storage_bridge_name": config.get("storage_bridge_name", "storagebr0"),
            "mgmt_bond_name": config.get("mgmt_bond_name", "bond-mgmt"),
            "storage_bond_name": config.get("storage_bond_name", "bond-storage"),
            "storage_backend": config.get("storage_backend", ""),
            "ceph_public_network": config.get("ceph_public_network", ""),
            "ha_mode": bool(config.get("ha_mode", False)),
            "primary_dns": config.get("primary_dns", ""),
            "secondary_dns": config.get("secondary_dns", ""),
            "nfs_server_ip": config.get("nfs_server_ip", ""),
            "nfs_primary_path": config.get("nfs_primary_path", "/export/primary"),
            "nfs_secondary_path": config.get("nfs_secondary_path", "/export/secondary"),
            "nfs_system_reserved_path": config.get("nfs_system_reserved_path", "/export/system_reserved"),
            "public_separate": config.get("public_separate", False),
            "guest_separate": config.get("guest_separate", False),
            "public_bond": config.get("public_bond", False),
            "guest_bond": config.get("guest_bond", False),
        }

        if config.get("ha_mode"):
            response["ha_vip"] = config.get("ha_vip", "")
            response["ha_mgmt_ips"] = config.get("ha_mgmt_ips", [])
        else:
            response["mgmt_ip"] = config.get("mgmt_ip", "")

        return response

    def _build_ceph_config_response(self) -> dict:
        """Read Ceph config, keyring, and public key files from the management node.

        Returns dict with keys: ceph_conf, ceph_keyring, ceph_pub (file contents as strings).

        Raises:
            ConfigNotAvailableError: If the Ceph config files are missing.
        """
        ceph_conf_path = "/etc/ceph/ceph.conf"
        ceph_keyring_path = "/etc/ceph/ceph.client.admin.keyring"
        ceph_pub_path = "/etc/ceph/ceph.pub"

        if not os.path.exists(ceph_conf_path):
            raise ConfigNotAvailableError("Ceph configuration not available")

        try:
            with open(ceph_conf_path, "r") as f:
                ceph_conf = f.read()
        except OSError:
            raise ConfigNotAvailableError("Cannot read ceph.conf")

        ceph_keyring = ""
        if os.path.exists(ceph_keyring_path):
            try:
                with open(ceph_keyring_path, "r") as f:
                    ceph_keyring = f.read()
            except OSError:
                logger.warning("Could not read Ceph admin keyring")

        ceph_pub = ""
        if os.path.exists(ceph_pub_path):
            try:
                with open(ceph_pub_path, "r") as f:
                    ceph_pub = f.read()
            except OSError:
                logger.warning("Could not read Ceph public key")

        return {
            "ceph_conf": ceph_conf,
            "ceph_keyring": ceph_keyring,
            "ceph_pub": ceph_pub,
        }

    def _build_ha_status_response(self) -> dict:
        """Read config.yaml and build a lightweight HA status response.

        Returns dict with keys: ha_mode, ha_vip, config_version.
        When ha_mode is False, ha_vip is returned as an empty string.

        Raises:
            ConfigNotAvailableError: If the config file is missing or unreadable.

        Requirements: 1.1, 1.2, 1.3, 1.4
        """
        config = load_config()
        if config is None:
            raise ConfigNotAvailableError("Configuration not available")

        ha_mode = bool(config.get("ha_mode", False))
        ha_vip = config.get("ha_vip", "") if ha_mode else ""
        config_version = compute_config_version(config)

        return {
            "ha_mode": ha_mode,
            "ha_vip": ha_vip,
            "config_version": config_version,
        }

    def _build_ha_config_response(self) -> dict:
        """Read config.yaml and build the full HA configuration response.

        Returns dict with keys: ha_mode, ha_vip, ha_mgmt_ips,
        ha_mysql_ips, ha_haproxy_ips, config_version.
        When ha_mode is False, ha_vip and the IP list fields are
        returned as empty values.

        Raises:
            ConfigNotAvailableError: If the config file is missing or unreadable.

        Requirements: 2.1, 2.2, 2.3
        """
        config = load_config()
        if config is None:
            raise ConfigNotAvailableError("HA configuration not available")

        ha_mode = bool(config.get("ha_mode", False))
        config_version = compute_config_version(config)

        if ha_mode:
            ha_vip = config.get("ha_vip", "")
            ha_mgmt_ips = config.get("ha_mgmt_ips", [])
            ha_mysql_ips = config.get("ha_mysql_ips", [])
            ha_haproxy_ips = config.get("ha_haproxy_ips", [])
        else:
            ha_vip = ""
            ha_mgmt_ips = []
            ha_mysql_ips = []
            ha_haproxy_ips = []

        return {
            "ha_mode": ha_mode,
            "ha_vip": ha_vip,
            "ha_mgmt_ips": ha_mgmt_ips,
            "ha_mysql_ips": ha_mysql_ips,
            "ha_haproxy_ips": ha_haproxy_ips,
            "config_version": config_version,
        }


    def _build_vm_placement_response(self) -> dict:
        """Build the VM placement response from the registry.

        Returns a dict with a "placements" key containing a list of
        placement entries. If no registry is configured, returns an
        empty list.

        Requirements: 4.1, 4.2
        """
        if self.vm_placement_registry is None:
            return {"placements": []}
        return {"placements": self.vm_placement_registry.get_all_placements()}

    def _build_follower_nodes_response(self) -> dict:
        """Build the follower nodes response from the MembershipRegistry.

        Returns a dict with a "nodes" key containing a sorted list of
        registered follower node IPs. If no cluster coordinator is
        configured, returns an empty list.

        Requirements: 5.1, 5.2
        """
        if self.cluster_coordinator is None:
            return {"nodes": []}
        return {"nodes": sorted(self.cluster_coordinator.get_vcontroller_nodes())}


class ConfigNotAvailableError(Exception):
    """Raised when the cluster configuration file is missing or unreadable."""
