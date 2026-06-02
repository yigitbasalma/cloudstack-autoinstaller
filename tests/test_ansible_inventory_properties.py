# Feature: tui-enable-ha, Property 7: Ansible inventory completeness
"""
Property-based test for Ansible inventory completeness.

For any valid HA configuration, the generated Ansible inventory should contain
entries for all 3 management server IPs, all 3 MySQL server IPs, and both
HAProxy node IPs, each with the correct ansible_host value.

Validates: Requirements 7.1
"""

import os
import sys
import tempfile
from unittest.mock import MagicMock

from hypothesis import given, settings
from hypothesis import strategies as st

# Stub libvirt before importing vcontroller modules
if "libvirt" not in sys.modules:
    sys.modules["libvirt"] = MagicMock()

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))

import src.ansible_manager as _ansible_mod
from src.ansible_manager import AnsibleManager

# Patch get_ssh_private_key_path at module level to avoid filesystem access
_ansible_mod.get_ssh_private_key_path = lambda: "/tmp/fake_key"


# ---------------------------------------------------------------------------
# Hypothesis strategies
# ---------------------------------------------------------------------------

valid_ipv4 = st.tuples(
    st.integers(min_value=1, max_value=254),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=1, max_value=254),
).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}")

safe_str = st.from_regex(r"[a-z][a-z0-9_]{2,12}", fullmatch=True)


def ha_config_strategy():
    """Generate a valid HA configuration dict with all required fields."""
    return st.fixed_dictionaries({
        "ha_mode": st.just(True),
        "ha_mgmt_ips": st.lists(valid_ipv4, min_size=3, max_size=3),
        "ha_mysql_ips": st.lists(valid_ipv4, min_size=3, max_size=3),
        "ha_haproxy_ips": st.lists(valid_ipv4, min_size=2, max_size=2),
        "ha_vip": valid_ipv4,
        "cluster_name": safe_str,
        "db_mode": st.just("auto"),
        "mgmt_ip": valid_ipv4,
    })


# ---------------------------------------------------------------------------
# Property 7: Ansible inventory completeness
# Feature: tui-enable-ha, Property 7: Ansible inventory completeness
# ---------------------------------------------------------------------------


@given(config=ha_config_strategy())
@settings(max_examples=100, deadline=None)
def test_property7_inventory_contains_all_ha_entries(config):
    """
    **Validates: Requirements 7.1**

    For any valid HA configuration, the generated Ansible inventory should
    contain entries for all 3 management server IPs, all 3 MySQL server IPs,
    and both HAProxy node IPs, each with the correct ansible_host value.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        manager = AnsibleManager(playbook_dir=tmpdir)
        manager.generate_inventory(config, vm_ips={})

        with open(manager.inventory_path, "r") as f:
            inventory = f.read()

    # Verify all 3 management server IPs with correct ansible_host
    for idx, ip in enumerate(config["ha_mgmt_ips"], 1):
        expected = f"cloudstack-management-{idx} ansible_host={ip}"
        assert expected in inventory, (
            f"Management server {idx} entry not found: {expected!r}\n"
            f"Inventory:\n{inventory}"
        )

    # Verify all 3 MySQL server IPs with correct ansible_host
    for idx, ip in enumerate(config["ha_mysql_ips"], 1):
        expected = f"cloudstack-mysql-{idx} ansible_host={ip}"
        assert expected in inventory, (
            f"MySQL server {idx} entry not found: {expected!r}\n"
            f"Inventory:\n{inventory}"
        )

    # Verify both HAProxy node IPs with correct ansible_host
    for idx, ip in enumerate(config["ha_haproxy_ips"], 1):
        expected = f"haproxy-{idx} ansible_host={ip}"
        assert expected in inventory, (
            f"HAProxy node {idx} entry not found: {expected!r}\n"
            f"Inventory:\n{inventory}"
        )

    # Verify section headers exist
    assert "[management]" in inventory, "Missing [management] section"
    assert "[database]" in inventory, "Missing [database] section"
    assert "[haproxy]" in inventory, "Missing [haproxy] section"
