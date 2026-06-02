# Feature: vcontroller-refactor, Property 3: Template rendering produces valid YAML
# Feature: vcontroller-refactor, Property 4: Cloud-init output equivalence
"""
Property-based tests for cloud-init Jinja2 template rendering.

**Validates: Requirements 3.2, 3.3, 3.4, 3.5, 5.3**
"""

import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))

import yaml
from hypothesis import given, settings, assume
from hypothesis import strategies as st

from src.cloudinit import (
    generate_management_user_data,
    generate_mysql_user_data,
    generate_default_user_data,
    _original_generate_management_user_data,
    _original_generate_mysql_user_data,
    _original_generate_default_user_data,
)
from src.config import resolve_mysql_ip


# --- Hypothesis strategies ---

_octet = st.integers(min_value=0, max_value=255)

ipv4_address = st.tuples(_octet, _octet, _octet, _octet).map(
    lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}"
)

# Prefix lengths for network masks
prefix_strategy = st.integers(min_value=1, max_value=32)

# Safe alphanumeric text for VM names (avoid YAML-special characters)
# VM names should be simple identifiers like "cloudstack-management", "cloudstack-mysql-1"
safe_vm_name = st.from_regex(r"[a-z][a-z0-9\-]{0,29}", fullmatch=True)

# Safe text for passwords and SSH keys — avoid characters that break YAML
# (no colons at start, no #, no newlines, no quotes that would break inline YAML)
safe_password = st.from_regex(r"[A-Za-z0-9!@$%^&*]{1,30}", fullmatch=True)

safe_ssh_key = st.from_regex(r"ssh-rsa [A-Za-z0-9+/=]{10,60}", fullmatch=True)

# DNS server IPs
dns_ip = ipv4_address

# Non-empty IP list for HA
ip_list = st.lists(ipv4_address, min_size=1, max_size=5)


# --- Credential strategy ---

creds_strategy = st.fixed_dictionaries({
    "root_password": safe_password,
    "user_password": safe_password,
    "ssh_public_key": safe_ssh_key,
})


# --- Config strategies for each VM type ---

management_config = st.fixed_dictionaries(
    {
        "mgmt_ip": ipv4_address,
        "host_gw": ipv4_address,
        "host_prefix": prefix_strategy,
        "primary_dns": dns_ip,
        "secondary_dns": dns_ip,
    },
    optional={
        "storage_separate": st.just(False),
        "mgmt_storage_ip": st.none(),
        "storage_prefix": prefix_strategy,
    },
)

# Management config with storage_separate=True and a storage IP
management_config_with_storage = st.fixed_dictionaries({
    "mgmt_ip": ipv4_address,
    "host_gw": ipv4_address,
    "host_prefix": prefix_strategy,
    "primary_dns": dns_ip,
    "secondary_dns": dns_ip,
    "storage_separate": st.just(True),
    "mgmt_storage_ip": ipv4_address,
    "storage_prefix": prefix_strategy,
})

any_management_config = st.one_of(management_config, management_config_with_storage)

# MySQL standalone config — uses resolve_mysql_ip
mysql_standalone_config = st.fixed_dictionaries(
    {
        "mgmt_ip": ipv4_address,
        "host_gw": ipv4_address,
        "host_prefix": prefix_strategy,
        "primary_dns": dns_ip,
        "secondary_dns": dns_ip,
    },
    optional={
        "mysql_ip": ipv4_address,
        "db_host": ipv4_address,
    },
)

# MySQL HA config with ha_mysql_ips
mysql_ha_config = st.fixed_dictionaries({
    "ha_mode": st.just(True),
    "ha_mysql_ips": ip_list,
    "host_gw": ipv4_address,
    "host_prefix": prefix_strategy,
    "primary_dns": dns_ip,
    "secondary_dns": dns_ip,
    "mgmt_ip": ipv4_address,
})

any_mysql_config = st.one_of(mysql_standalone_config, mysql_ha_config)

# Default VM config — only needs vm_name and creds
default_config = st.fixed_dictionaries({}, optional={})


# --- VM name strategies for MySQL (affects HA IP indexing) ---

# Simple name (with index suffix, standalone uses -1)
simple_mysql_name = st.just("cloudstack-mysql-1")

# Indexed name like "cloudstack-mysql-1", "cloudstack-mysql-2"
indexed_mysql_name = st.integers(min_value=1, max_value=5).map(
    lambda i: f"cloudstack-mysql-{i}"
)

any_mysql_name = st.one_of(simple_mysql_name, indexed_mysql_name)


# ---------------------------------------------------------------------------
# Property 3: Template Rendering Produces Valid YAML
# ---------------------------------------------------------------------------


@given(
    vm_name=safe_vm_name,
    config=any_management_config,
    creds=creds_strategy,
)
@settings(max_examples=25)
def test_property3_management_template_produces_valid_yaml(vm_name, config, creds):
    """
    **Validates: Requirements 3.2**

    For any valid config dict and credentials, rendering the management
    Jinja2 template SHALL produce output that is valid YAML and contains
    the expected top-level keys (hostname, chpasswd, users, bootcmd).
    """
    output = generate_management_user_data(vm_name, config, creds)

    # Must be parseable YAML
    parsed = yaml.safe_load(output)
    assert isinstance(parsed, dict), "Rendered output is not a YAML mapping"

    # Must contain expected top-level keys
    assert "hostname" in parsed
    assert "chpasswd" in parsed
    assert "users" in parsed
    assert "bootcmd" in parsed


@given(
    vm_name=any_mysql_name,
    config=any_mysql_config,
    creds=creds_strategy,
)
@settings(max_examples=25)
def test_property3_mysql_template_produces_valid_yaml(vm_name, config, creds):
    """
    **Validates: Requirements 3.3**

    For any valid config dict and credentials, rendering the MySQL
    Jinja2 template SHALL produce output that is valid YAML and contains
    the expected top-level keys (hostname, chpasswd, users, bootcmd).
    """
    output = generate_mysql_user_data(vm_name, config, creds)

    parsed = yaml.safe_load(output)
    assert isinstance(parsed, dict), "Rendered output is not a YAML mapping"

    assert "hostname" in parsed
    assert "chpasswd" in parsed
    assert "users" in parsed
    assert "bootcmd" in parsed


@given(
    vm_name=safe_vm_name,
    creds=creds_strategy,
)
@settings(max_examples=25)
def test_property3_default_template_produces_valid_yaml(vm_name, creds):
    """
    **Validates: Requirements 3.4**

    For any valid config dict and credentials, rendering the default
    Jinja2 template SHALL produce output that is valid YAML and contains
    the expected top-level keys (hostname, chpasswd, users, bootcmd).
    """
    config = {}
    output = generate_default_user_data(vm_name, config, creds)

    parsed = yaml.safe_load(output)
    assert isinstance(parsed, dict), "Rendered output is not a YAML mapping"

    assert "hostname" in parsed
    assert "chpasswd" in parsed
    assert "users" in parsed
    assert "bootcmd" in parsed


# ---------------------------------------------------------------------------
# Property 4: Cloud-Init Output Equivalence
# ---------------------------------------------------------------------------


@given(
    vm_name=safe_vm_name,
    config=any_management_config,
    creds=creds_strategy,
)
@settings(max_examples=25)
def test_property4_management_output_equivalence(vm_name, config, creds):
    """
    **Validates: Requirements 3.5, 5.3**

    For any valid config dict and credentials, the Jinja2 template rendering
    for management VMs SHALL produce output character-equivalent to the
    original f-string implementation.
    """
    jinja_output = generate_management_user_data(vm_name, config, creds)
    fstring_output = _original_generate_management_user_data(vm_name, config, creds)
    assert jinja_output == fstring_output


@given(
    vm_name=any_mysql_name,
    config=any_mysql_config,
    creds=creds_strategy,
)
@settings(max_examples=25)
def test_property4_mysql_output_equivalence(vm_name, config, creds):
    """
    **Validates: Requirements 3.5, 5.3**

    For any valid config dict and credentials, the Jinja2 template rendering
    for MySQL VMs SHALL produce output character-equivalent to the original
    f-string implementation.
    """
    jinja_output = generate_mysql_user_data(vm_name, config, creds)
    fstring_output = _original_generate_mysql_user_data(vm_name, config, creds)
    assert jinja_output == fstring_output


@given(
    vm_name=safe_vm_name,
    creds=creds_strategy,
)
@settings(max_examples=25)
def test_property4_default_output_equivalence(vm_name, creds):
    """
    **Validates: Requirements 3.5, 5.3**

    For any valid config dict and credentials, the Jinja2 template rendering
    for default VMs SHALL produce output character-equivalent to the original
    f-string implementation.
    """
    config = {}
    jinja_output = generate_default_user_data(vm_name, config, creds)
    fstring_output = _original_generate_default_user_data(vm_name, config, creds)
    assert jinja_output == fstring_output
