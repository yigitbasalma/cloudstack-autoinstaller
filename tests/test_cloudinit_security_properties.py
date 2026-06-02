# Feature: cluster-security-hardening
"""
Property-based tests for cloud-init SSH hardening.

This file covers Property 10 from the design document:
  Cloud-init SSH hardening — rendered output contains `ssh_pwauth: false`
  and does not contain `ssh_pwauth: true`.
"""

import os
import sys

from hypothesis import given, settings
from hypothesis import strategies as st
from jinja2 import Environment, FileSystemLoader

# Resolve the templates directory relative to this test file
TEMPLATES_DIR = os.path.join(
    os.path.dirname(__file__), "..", "vcontroller", "templates"
)

env = Environment(
    loader=FileSystemLoader(TEMPLATES_DIR),
    undefined=__import__("jinja2").Undefined,  # allow missing optional vars
)

# --- Hypothesis strategies ---

# Hostnames: simple alphanumeric names
hostnames = st.from_regex(r"[a-z][a-z0-9\-]{0,20}", fullmatch=True)

# IPv4 addresses
ipv4_addresses = st.tuples(
    st.integers(min_value=1, max_value=254),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=1, max_value=254),
).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}")

# CIDR prefix lengths
prefix_lengths = st.integers(min_value=8, max_value=30).map(str)

# Passwords: printable ASCII, no Jinja2-breaking chars
passwords = st.text(
    alphabet=st.characters(
        whitelist_categories=("L", "N"),
        min_codepoint=48,
        max_codepoint=122,
    ),
    min_size=8,
    max_size=32,
)

# SSH public keys (simplified but realistic format)
ssh_public_keys = st.text(
    alphabet=st.characters(whitelist_categories=("L", "N")),
    min_size=20,
    max_size=60,
).map(lambda s: f"ssh-rsa {s} test@host")

# DNS server strings
dns_servers = ipv4_addresses


# --- Template variable strategies per template ---

def management_vars():
    """Strategy for management.yaml.j2 template variables."""
    return st.fixed_dictionaries({
        "vm_name": hostnames,
        "root_password": passwords,
        "user_password": passwords,
        "ssh_public_key": ssh_public_keys,
        "mgmt_ip": ipv4_addresses,
        "mgmt_prefix": prefix_lengths,
        "gateway": ipv4_addresses,
        "dns_servers": dns_servers,
        "storage_separate": st.booleans(),
        "mgmt_storage_ip": ipv4_addresses,
        "storage_prefix": prefix_lengths,
    })


def mysql_vars():
    """Strategy for mysql.yaml.j2 template variables."""
    return st.fixed_dictionaries({
        "vm_name": hostnames,
        "root_password": passwords,
        "user_password": passwords,
        "ssh_public_key": ssh_public_keys,
        "mysql_ip": ipv4_addresses,
        "mgmt_prefix": prefix_lengths,
        "gateway": ipv4_addresses,
        "dns_servers": dns_servers,
    })


def haproxy_vars():
    """Strategy for haproxy.yaml.j2 template variables."""
    return st.fixed_dictionaries({
        "vm_name": hostnames,
        "root_password": passwords,
        "user_password": passwords,
        "ssh_public_key": ssh_public_keys,
        "haproxy_ip": ipv4_addresses,
        "mgmt_prefix": prefix_lengths,
        "gateway": ipv4_addresses,
        "dns_servers": dns_servers,
    })


# --- Property 10: Cloud-init SSH hardening ---


@given(template_vars=management_vars())
@settings(max_examples=100)
def test_property10_management_ssh_pwauth_disabled(template_vars):
    """
    **Validates: Requirements 9.1**

    For any valid template variables, the rendered management.yaml.j2
    contains `ssh_pwauth: false` and does not contain `ssh_pwauth: true`.
    """
    template = env.get_template("management.yaml.j2")
    rendered = template.render(**template_vars)

    assert "ssh_pwauth: false" in rendered, (
        "management.yaml.j2 must contain 'ssh_pwauth: false'"
    )
    assert "ssh_pwauth: true" not in rendered, (
        "management.yaml.j2 must NOT contain 'ssh_pwauth: true'"
    )


@given(template_vars=mysql_vars())
@settings(max_examples=100)
def test_property10_mysql_ssh_pwauth_disabled(template_vars):
    """
    **Validates: Requirements 9.1**

    For any valid template variables, the rendered mysql.yaml.j2
    contains `ssh_pwauth: false` and does not contain `ssh_pwauth: true`.
    """
    template = env.get_template("mysql.yaml.j2")
    rendered = template.render(**template_vars)

    assert "ssh_pwauth: false" in rendered, (
        "mysql.yaml.j2 must contain 'ssh_pwauth: false'"
    )
    assert "ssh_pwauth: true" not in rendered, (
        "mysql.yaml.j2 must NOT contain 'ssh_pwauth: true'"
    )


@given(template_vars=haproxy_vars())
@settings(max_examples=100)
def test_property10_haproxy_ssh_pwauth_disabled(template_vars):
    """
    **Validates: Requirements 9.1**

    For any valid template variables, the rendered haproxy.yaml.j2
    contains `ssh_pwauth: false` and does not contain `ssh_pwauth: true`.
    """
    template = env.get_template("haproxy.yaml.j2")
    rendered = template.render(**template_vars)

    assert "ssh_pwauth: false" in rendered, (
        "haproxy.yaml.j2 must contain 'ssh_pwauth: false'"
    )
    assert "ssh_pwauth: true" not in rendered, (
        "haproxy.yaml.j2 must NOT contain 'ssh_pwauth: true'"
    )
