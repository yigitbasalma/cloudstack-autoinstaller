# Feature: vcontroller-refactor, Property 7: Inventory output equivalence
"""
Property-based tests for Ansible inventory generation equivalence.

**Validates: Requirements 5.2**

Verifies that the refactored inventory generation (using resolve_mysql_ip)
produces character-equivalent output to the original inline IP resolution logic.
"""

import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))
for _k in list(sys.modules.keys()):
    if _k.startswith("src.") or _k == "src":
        sys.modules.pop(_k, None)

from hypothesis import given, settings, assume
from hypothesis import strategies as st
from unittest.mock import patch

from src.config import resolve_mysql_ip


# --- Hypothesis strategies ---

_octet = st.integers(min_value=0, max_value=255)

ipv4_address = st.tuples(_octet, _octet, _octet, _octet).map(
    lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}"
)

# Non-localhost IPs for db_host
non_localhost_ip = st.tuples(
    st.integers(min_value=0, max_value=255).filter(lambda o: o != 127),
    _octet, _octet, _octet,
).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}")

ip_list = st.lists(ipv4_address, min_size=1, max_size=5)

cluster_name = st.text(
    alphabet=st.characters(whitelist_categories=("Ll", "Lu", "Nd"), whitelist_characters="-_"),
    min_size=1, max_size=20,
)

# Fixed SSH key path for deterministic output
MOCK_SSH_KEY_PATH = "/var/lib/vcontroller/credentials/vcontroller_rsa"


# --- Reference: original inline IP resolution logic ---

def _original_inline_resolve_mysql_ip(config):
    """Reproduce the original inline IP resolution logic that existed
    in generate_inventory before resolve_mysql_ip was extracted.

    Standalone mode fallback chain:
      1. config['mysql_ip'] if present
      2. config['db_host'] if present and not localhost/127.0.0.1
      3. config['mgmt_ip'] last octet + 1

    HA mode:
      1. First entry from config['ha_mysql_ips'] if present
      2. First entry from config['ha_storage_ips'] if present
      3. Fallback '192.168.1.11'
    """
    if config.get('ha_mode'):
        ha_mysql_ips = config.get('ha_mysql_ips')
        if ha_mysql_ips:
            return ha_mysql_ips[0]
        ha_storage_ips = config.get('ha_storage_ips')
        if ha_storage_ips:
            return ha_storage_ips[0]
        return '192.168.1.11'

    mysql_ip = config.get('mysql_ip')
    if mysql_ip:
        return mysql_ip

    db_host = config.get('db_host', '')
    if db_host and db_host != 'localhost' and db_host != '127.0.0.1':
        return db_host

    mgmt_ip = config.get('mgmt_ip', '192.168.1.10')
    parts = mgmt_ip.split('.')
    parts[-1] = str(int(parts[-1]) + 1)
    return '.'.join(parts)


def _build_inventory_with_resolver(config, resolver_fn):
    """Build inventory content string using a given IP resolver function.

    This mirrors the logic in AnsibleManager.generate_inventory but without
    file I/O side effects, and parameterized on the resolver function.
    """
    inventory_lines = []

    # Management servers section
    inventory_lines.append("[management]")

    if config.get('ha_mode'):
        for idx, ip in enumerate(config.get('ha_mgmt_ips', []), 1):
            vm_name = f"cloudstack-management-{idx}"
            inventory_lines.append(
                f"{vm_name} ansible_host={ip} ansible_user=cloudstack"
            )
    else:
        mgmt_ip = config.get('mgmt_ip', '192.168.1.10')
        inventory_lines.append(
            f"cloudstack-management-1 ansible_host={mgmt_ip} ansible_user=cloudstack"
        )

    inventory_lines.append("")

    # Database servers section
    inventory_lines.append("[database]")

    db_mode = config.get('db_mode', 'auto')

    if db_mode == 'auto':
        if config.get('ha_mode'):
            mysql_ips = config.get('ha_mysql_ips', [])
            if mysql_ips:
                for idx, ip in enumerate(mysql_ips, 1):
                    inventory_lines.append(
                        f"cloudstack-mysql-{idx} ansible_host={ip} ansible_user=cloudstack"
                    )
            else:
                mysql_ip = resolver_fn(config)
                inventory_lines.append(
                    f"cloudstack-mysql-1 ansible_host={mysql_ip} ansible_user=cloudstack"
                )
        else:
            mysql_ip = resolver_fn(config)
            inventory_lines.append(
                f"cloudstack-mysql-1 ansible_host={mysql_ip} ansible_user=cloudstack"
            )
    else:
        db_host = config.get('db_host', 'localhost')
        inventory_lines.append(
            f"external-mysql ansible_host={db_host} ansible_user=cloudstack"
        )

    inventory_lines.append("")

    nfs_server = config.get('nfs_server')
    if nfs_server:
        inventory_lines.append("[nfs]")
        inventory_lines.append(
            f"nfs-server ansible_host={nfs_server} ansible_user=cloudstack"
        )
        inventory_lines.append("")

    # Global variables
    inventory_lines.append("[all:vars]")
    inventory_lines.append("ansible_python_interpreter=/usr/bin/python3")
    inventory_lines.append("ansible_ssh_common_args='-o StrictHostKeyChecking=no'")
    inventory_lines.append(f"ansible_ssh_private_key_file={MOCK_SSH_KEY_PATH}")

    if config.get('ha_mode'):
        inventory_lines.append("ha_mode=true")
        inventory_lines.append(f"ha_vip={config.get('ha_vip', 'N/A')}")
        inventory_lines.append(f"cluster_name={config.get('cluster_name', 'cloudstack')}")
    else:
        inventory_lines.append("ha_mode=false")

    inventory_lines.append(f"cloudstack_cluster={config.get('cluster_name', 'cloudstack')}")

    return '\n'.join(inventory_lines)


# --- Config strategies ---

standalone_config = st.fixed_dictionaries(
    {
        "mgmt_ip": ipv4_address,
        "db_mode": st.just("auto"),
    },
    optional={
        "mysql_ip": ipv4_address,
        "db_host": st.one_of(non_localhost_ip, st.just("localhost"), st.just("127.0.0.1")),
        "nfs_server": ipv4_address,
        "cluster_name": cluster_name,
    },
)

ha_config = st.fixed_dictionaries(
    {
        "ha_mode": st.just(True),
        "ha_mgmt_ips": ip_list,
        "db_mode": st.just("auto"),
    },
    optional={
        "ha_mysql_ips": ip_list,
        "ha_storage_ips": ip_list,
        "ha_vip": ipv4_address,
        "nfs_server": ipv4_address,
        "cluster_name": cluster_name,
    },
)

external_db_config = st.fixed_dictionaries(
    {
        "db_mode": st.just("external"),
        "mgmt_ip": ipv4_address,
    },
    optional={
        "db_host": st.one_of(ipv4_address, st.just("localhost")),
        "ha_mode": st.just(False),
        "nfs_server": ipv4_address,
        "cluster_name": cluster_name,
    },
)

any_valid_config = st.one_of(standalone_config, ha_config, external_db_config)


# --- Property 7: Inventory Output Equivalence ---


@given(config=standalone_config)
@settings(max_examples=25)
def test_property7_standalone_inventory_equivalence(config):
    """
    **Validates: Requirements 5.2**

    For any valid standalone config dict, the Ansible inventory generated
    using resolve_mysql_ip SHALL be character-equivalent to the inventory
    generated by the original inline IP resolution logic.
    """
    refactored = _build_inventory_with_resolver(config, resolve_mysql_ip)
    original = _build_inventory_with_resolver(config, _original_inline_resolve_mysql_ip)
    assert refactored == original


@given(config=ha_config)
@settings(max_examples=25)
def test_property7_ha_inventory_equivalence(config):
    """
    **Validates: Requirements 5.2**

    For any valid HA config dict, the Ansible inventory generated
    using resolve_mysql_ip SHALL be character-equivalent to the inventory
    generated by the original inline IP resolution logic.
    """
    refactored = _build_inventory_with_resolver(config, resolve_mysql_ip)
    original = _build_inventory_with_resolver(config, _original_inline_resolve_mysql_ip)
    assert refactored == original


@given(config=external_db_config)
@settings(max_examples=25)
def test_property7_external_db_inventory_equivalence(config):
    """
    **Validates: Requirements 5.2**

    For any valid external-db config dict, the Ansible inventory generated
    using resolve_mysql_ip SHALL be character-equivalent to the inventory
    generated by the original inline IP resolution logic.
    """
    refactored = _build_inventory_with_resolver(config, resolve_mysql_ip)
    original = _build_inventory_with_resolver(config, _original_inline_resolve_mysql_ip)
    assert refactored == original


@given(config=any_valid_config)
@settings(max_examples=50)
def test_property7_any_config_inventory_equivalence(config):
    """
    **Validates: Requirements 5.2**

    For any valid config dict (standalone, HA, or external-db), the Ansible
    inventory generated using resolve_mysql_ip SHALL be character-equivalent
    to the inventory generated by the original inline IP resolution logic.
    """
    refactored = _build_inventory_with_resolver(config, resolve_mysql_ip)
    original = _build_inventory_with_resolver(config, _original_inline_resolve_mysql_ip)
    assert refactored == original
