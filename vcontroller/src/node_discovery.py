"""
Automatic node discovery using UDP broadcast
Detects when nodes join or leave the cluster

NOTE: UDP broadcast discovery is disabled. Node join/leave events are now
handled exclusively by the TCP heartbeat system (ClusterCoordinator).
This module is kept as a shell for backward compatibility (get_local_ip,
get_all_nodes, get_node_count).
"""

import socket
import json
import time
import threading
import psutil
import logging
from typing import Dict, Callable, Optional

from .config import NODE_DISCOVERY_TIMEOUT
from . import audit_logger


class NodeDiscovery:
    """Automatic node discovery using UDP broadcast

    NOTE: UDP broadcast threads are disabled. start() and stop() are
    no-ops. Node join/leave events are handled by the TCP heartbeat.
    """

    BROADCAST_PORT = 5555
    HEARTBEAT_INTERVAL = 10  # seconds
    NODE_TIMEOUT = NODE_DISCOVERY_TIMEOUT  # seconds (configurable via env)

    def __init__(self):
        self.known_nodes: Dict[str, dict] = {}
        self.local_ip = self.get_local_ip()
        self.running = False

        logging.info("NodeDiscovery initialized (UDP broadcast disabled, using TCP heartbeat)")

    def get_local_ip(self) -> str:
        """Get local management IP address.

        Reads host_ip from config first (the management network IP),
        falls back to socket-based detection if config is unavailable.
        """
        try:
            from .config import load_config
            config = load_config()
            if config and config.get('host_ip'):
                ip = config['host_ip'].split('/')[0]
                if ip:
                    return ip
        except Exception:
            pass

        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(('8.8.8.8', 80))
            ip = s.getsockname()[0]
            s.close()
            return ip
        except Exception as e:
            logging.error(f"Error getting local IP: {e}")
            return '127.0.0.1'

    def get_node_resources(self) -> dict:
        """Get current node resources"""
        try:
            return {
                'cpu_count': psutil.cpu_count(),
                'cpu_percent': psutil.cpu_percent(interval=1),
                'memory_total': psutil.virtual_memory().total,
                'memory_available': psutil.virtual_memory().available,
                'memory_percent': psutil.virtual_memory().percent,
                'disk_free': psutil.disk_usage('/').free,
                'disk_total': psutil.disk_usage('/').total
            }
        except Exception as e:
            logging.error(f"Error getting resources: {e}")
            return {}

    def start(self):
        """No-op — UDP broadcast discovery is disabled."""
        logging.info("NodeDiscovery.start() called — UDP broadcast disabled, node events handled by TCP heartbeat")

    def stop(self):
        """No-op — UDP broadcast discovery is disabled."""
        logging.info("NodeDiscovery.stop() called — nothing to stop (UDP broadcast disabled)")

    def get_all_nodes(self) -> list:
        """Get list of all known nodes (including self)"""
        nodes = list(self.known_nodes.values())

        # Add self
        nodes.append({
            'ip': self.local_ip,
            'hostname': socket.gethostname(),
            'timestamp': time.time(),
            'role': 'cloudstack-node',
            'resources': self.get_node_resources(),
            'last_seen': time.time()
        })

        return nodes

    def get_node_count(self) -> int:
        """Get total number of nodes (including self)"""
        return len(self.known_nodes) + 1
