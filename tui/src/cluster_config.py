"""Cluster config fetcher for hypervisor node onboarding.

Handles fetching, validating, and serializing cluster topology
from the management node's Cluster API.
"""

import json
import urllib.request
import urllib.error

REQUIRED_TOPOLOGY_FIELDS = [
    "version", "cluster_name", "storage_separate", "mgmt_bond",
    "storage_bond", "bond_mode", "mgmt_bridge_name", "storage_bridge_name",
    "mgmt_bond_name", "storage_bond_name", "storage_backend",
    "ceph_public_network", "primary_dns"
]


def fetch_cluster_config(mgmt_ip: str, port: int = 8199, timeout: int = 5) -> dict:
    """Fetch cluster topology from management node.

    Performs an HTTP GET to the Cluster API and returns the parsed topology.

    Returns:
        {"ok": True, "topology": {...}} on success
        {"ok": False, "error": "..."} on failure
    """
    url = f"http://{mgmt_ip}:{port}/api/v1/cluster-config"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            body = response.read().decode("utf-8")
            topology = json.loads(body)
            return {"ok": True, "topology": topology}
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace") if e.fp else str(e.code)
        return {"ok": False, "error": f"Management node returned error: {e.code} - {detail}"}
    except (urllib.error.URLError, OSError):
        return {"ok": False, "error": f"Could not contact management node at {mgmt_ip}:{port}"}


def validate_topology(topology: dict) -> tuple[bool, str]:
    """Validate that all required fields are present in topology.

    Returns:
        (True, "") if valid
        (False, "missing fields: ...") if invalid
    """
    missing = [f for f in REQUIRED_TOPOLOGY_FIELDS if f not in topology]
    if missing:
        return (False, f"missing fields: {', '.join(missing)}")
    return (True, "")


def serialize_topology(topology: dict) -> str:
    """Serialize topology dict to JSON string."""
    return json.dumps(topology)


def deserialize_topology(json_str: str) -> dict:
    """Deserialize JSON string to topology dict."""
    return json.loads(json_str)
