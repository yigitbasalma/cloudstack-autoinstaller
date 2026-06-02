"""
Cloud-init configuration generator
"""

import os
from typing import Dict, Tuple

from jinja2 import Environment, FileSystemLoader, StrictUndefined, TemplateNotFound

from .config import resolve_mysql_ip
from .credentials import get_or_create_vm_credentials

TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'templates')


def _get_jinja_env() -> Environment:
    """Create Jinja2 environment with the templates directory."""
    return Environment(
        loader=FileSystemLoader(TEMPLATE_DIR),
        keep_trailing_newline=True,
        undefined=StrictUndefined,
    )


def generate_cloud_init(vm_name: str, config: Dict) -> Tuple[str, str]:
    """Generate cloud-init user-data and meta-data"""

    # Get or create credentials for this VM
    creds = get_or_create_vm_credentials(vm_name)

    # Determine VM type and configuration
    if 'haproxy' in vm_name:
        user_data = generate_haproxy_user_data(vm_name, config, creds)
    elif 'management' in vm_name:
        user_data = generate_management_user_data(vm_name, config, creds)
    elif 'mysql' in vm_name or 'database' in vm_name:
        user_data = generate_mysql_user_data(vm_name, config, creds)
    else:
        user_data = generate_default_user_data(vm_name, config, creds)

    meta_data = generate_meta_data(vm_name, config)

    return user_data, meta_data


def generate_meta_data(vm_name: str, config: Dict) -> str:
    """Generate meta-data for cloud-init"""
    return f"""instance-id: {vm_name}
local-hostname: {vm_name}
"""


# ---------------------------------------------------------------------------
# Helper functions for hostname/domain resolution
# ---------------------------------------------------------------------------

def _resolve_vm_hostname(vm_name: str, config: Dict) -> str:
    """Resolve the effective hostname for a VM.

    Returns config['vm_hostnames'][vm_name] if present, else vm_name.
    """
    vm_hostnames = config.get('vm_hostnames', {})
    return vm_hostnames.get(vm_name, vm_name)


def _resolve_domain(config: Dict) -> str:
    """Resolve the effective domain.

    Returns config['domain'] if present and non-empty, else 'cloud.local'.
    """
    domain = config.get('domain', '')
    return domain if domain else 'cloud.local'


def _build_hosts_entries(config: Dict) -> str:
    """Build /etc/hosts entries for all known hosts and VMs.

    Generates lines in the format: IP\tFQDN\tshort_hostname
    Includes: physical host + all VM IPs with their resolved hostnames.
    """
    domain = _resolve_domain(config)
    vm_hostnames = config.get('vm_hostnames', {})
    entries = []

    # Physical host entry
    host_ip = config.get('host_ip', '')
    host_hostname = config.get('hostname', 'cloudstack-installer')
    if host_ip:
        entries.append(f"{host_ip}\t{host_hostname}.{domain}\t{host_hostname}")

    # Management VM(s)
    if config.get('ha_mode'):
        for idx, ip in enumerate(config.get('ha_mgmt_ips', []), 1):
            vm_name = f"cloudstack-management-{idx}"
            hostname = vm_hostnames.get(vm_name, vm_name)
            entries.append(f"{ip}\t{hostname}.{domain}\t{hostname}")
        # MySQL VM(s)
        for idx, ip in enumerate(config.get('ha_mysql_ips', []), 1):
            vm_name = f"cloudstack-mysql-{idx}"
            hostname = vm_hostnames.get(vm_name, vm_name)
            entries.append(f"{ip}\t{hostname}.{domain}\t{hostname}")
        # HAProxy VM(s)
        for idx, ip in enumerate(config.get('ha_haproxy_ips', []), 1):
            vm_name = f"cloudstack-haproxy-{idx}"
            hostname = vm_hostnames.get(vm_name, vm_name)
            entries.append(f"{ip}\t{hostname}.{domain}\t{hostname}")
        # VIP entry
        ha_vip = config.get('ha_vip', '')
        if ha_vip:
            entries.append(f"{ha_vip}\tvip.{domain}\tvip")
    else:
        # Standalone management VM
        mgmt_ip = config.get('mgmt_ip', '')
        if mgmt_ip:
            vm_name = "cloudstack-management-1"
            hostname = vm_hostnames.get(vm_name, vm_name)
            entries.append(f"{mgmt_ip}\t{hostname}.{domain}\t{hostname}")
        # Standalone MySQL VM
        mysql_ip = config.get('mysql_ip', '')
        if mysql_ip:
            vm_name = "cloudstack-mysql-1"
            hostname = vm_hostnames.get(vm_name, vm_name)
            entries.append(f"{mysql_ip}\t{hostname}.{domain}\t{hostname}")

    return "\n".join(entries)


# ---------------------------------------------------------------------------
# Jinja2-based generate functions (current implementation)
# ---------------------------------------------------------------------------

def generate_management_user_data(vm_name: str, config: Dict, creds: Dict) -> str:
    """Render management.yaml.j2 with config and credential variables."""
    env = _get_jinja_env()
    template_name = 'management.yaml.j2'
    try:
        template = env.get_template(template_name)
    except TemplateNotFound:
        raise FileNotFoundError(
            f"Cloud-init template '{template_name}' not found in {TEMPLATE_DIR}"
        )

    mgmt_ip = config.get('mgmt_ip', '192.168.1.10')
    gateway = config.get('host_gw', '192.168.1.1')
    mgmt_prefix = config.get('host_prefix', 24)

    primary_dns = config.get('primary_dns', '8.8.8.8')
    secondary_dns = config.get('secondary_dns', '8.8.4.4')
    dns_servers = f"{primary_dns};{secondary_dns};" if secondary_dns else f"{primary_dns};"

    storage_separate = config.get('storage_separate', False)
    mgmt_storage_ip = config.get('mgmt_storage_ip')
    storage_prefix = config.get('storage_prefix', 24)

    root_password = creds.get('root_password', 'changeme')
    user_password = creds.get('user_password', 'changeme')
    ssh_public_key = creds.get('ssh_public_key', '')

    vm_hostname = _resolve_vm_hostname(vm_name, config)
    domain = _resolve_domain(config)

    return template.render(
        vm_name=vm_name,
        vm_hostname=vm_hostname,
        domain=domain,
        mgmt_ip=mgmt_ip,
        mgmt_prefix=mgmt_prefix,
        gateway=gateway,
        dns_servers=dns_servers,
        root_password=root_password,
        user_password=user_password,
        ssh_public_key=ssh_public_key,
        storage_separate=storage_separate,
        mgmt_storage_ip=mgmt_storage_ip,
        storage_prefix=storage_prefix,
    )


def generate_mysql_user_data(vm_name: str, config: Dict, creds: Dict) -> str:
    """Render mysql.yaml.j2 — uses resolve_mysql_ip for IP resolution."""
    env = _get_jinja_env()
    template_name = 'mysql.yaml.j2'
    try:
        template = env.get_template(template_name)
    except TemplateNotFound:
        raise FileNotFoundError(
            f"Cloud-init template '{template_name}' not found in {TEMPLATE_DIR}"
        )

    # Determine MySQL IP based on configuration
    if config.get('ha_mode'):
        mysql_ips = config.get('ha_mysql_ips', [])
        if mysql_ips:
            if '-' in vm_name and vm_name.split('-')[-1].isdigit():
                idx = int(vm_name.split('-')[-1]) - 1
                mysql_ip = mysql_ips[idx] if idx < len(mysql_ips) else mysql_ips[0]
            else:
                mysql_ip = mysql_ips[0]
        else:
            mysql_ip = resolve_mysql_ip(config)
    else:
        mysql_ip = resolve_mysql_ip(config)

    gateway = config.get('host_gw', '192.168.1.1')
    mgmt_prefix = config.get('host_prefix', 24)

    primary_dns = config.get('primary_dns', '8.8.8.8')
    secondary_dns = config.get('secondary_dns', '8.8.4.4')
    dns_servers = f"{primary_dns};{secondary_dns};" if secondary_dns else f"{primary_dns};"

    root_password = creds.get('root_password', 'changeme')
    user_password = creds.get('user_password', 'changeme')
    ssh_public_key = creds.get('ssh_public_key', '')

    vm_hostname = _resolve_vm_hostname(vm_name, config)
    domain = _resolve_domain(config)

    return template.render(
        vm_name=vm_name,
        vm_hostname=vm_hostname,
        domain=domain,
        mysql_ip=mysql_ip,
        mgmt_prefix=mgmt_prefix,
        gateway=gateway,
        dns_servers=dns_servers,
        root_password=root_password,
        user_password=user_password,
        ssh_public_key=ssh_public_key,
    )


def generate_haproxy_user_data(vm_name: str, config: Dict, creds: Dict) -> str:
    """Render haproxy.yaml.j2 with config and credential variables."""
    env = _get_jinja_env()
    template_name = 'haproxy.yaml.j2'
    try:
        template = env.get_template(template_name)
    except TemplateNotFound:
        raise FileNotFoundError(
            f"Cloud-init template '{template_name}' not found in {TEMPLATE_DIR}"
        )

    # Determine HAProxy IP based on VM index
    haproxy_ips = config.get('ha_haproxy_ips', [])
    if haproxy_ips:
        if '-' in vm_name and vm_name.split('-')[-1].isdigit():
            idx = int(vm_name.split('-')[-1]) - 1
            haproxy_ip = haproxy_ips[idx] if idx < len(haproxy_ips) else haproxy_ips[0]
        else:
            haproxy_ip = haproxy_ips[0]
    else:
        haproxy_ip = '192.168.1.20'

    gateway = config.get('host_gw', '192.168.1.1')
    mgmt_prefix = config.get('host_prefix', 24)

    primary_dns = config.get('primary_dns', '8.8.8.8')
    secondary_dns = config.get('secondary_dns', '8.8.4.4')
    dns_servers = f"{primary_dns};{secondary_dns};" if secondary_dns else f"{primary_dns};"

    root_password = creds.get('root_password', 'changeme')
    user_password = creds.get('user_password', 'changeme')
    ssh_public_key = creds.get('ssh_public_key', '')

    vm_hostname = _resolve_vm_hostname(vm_name, config)
    domain = _resolve_domain(config)

    return template.render(
        vm_name=vm_name,
        vm_hostname=vm_hostname,
        domain=domain,
        haproxy_ip=haproxy_ip,
        mgmt_prefix=mgmt_prefix,
        gateway=gateway,
        dns_servers=dns_servers,
        root_password=root_password,
        user_password=user_password,
        ssh_public_key=ssh_public_key,
    )


def generate_default_user_data(vm_name: str, config: Dict, creds: Dict) -> str:
    """Render default.yaml.j2 with config and credential variables."""
    env = _get_jinja_env()
    template_name = 'default.yaml.j2'
    try:
        template = env.get_template(template_name)
    except TemplateNotFound:
        raise FileNotFoundError(
            f"Cloud-init template '{template_name}' not found in {TEMPLATE_DIR}"
        )

    user_password = creds.get('user_password', 'changeme')
    ssh_public_key = creds.get('ssh_public_key', '')

    vm_hostname = _resolve_vm_hostname(vm_name, config)
    domain = _resolve_domain(config)

    return template.render(
        vm_name=vm_name,
        vm_hostname=vm_hostname,
        domain=domain,
        user_password=user_password,
        ssh_public_key=ssh_public_key,
    )


# ---------------------------------------------------------------------------
# Original f-string implementations (kept for equivalence property tests)
# ---------------------------------------------------------------------------

def _original_generate_management_user_data(vm_name: str, config: Dict, creds: Dict) -> str:
    """Original f-string implementation of management user-data generation."""

    mgmt_ip = config.get('mgmt_ip', '192.168.1.10')
    gateway = config.get('host_gw', '192.168.1.1')
    mgmt_prefix = config.get('host_prefix', 24)

    primary_dns = config.get('primary_dns', '8.8.8.8')
    secondary_dns = config.get('secondary_dns', '8.8.4.4')
    if secondary_dns:
        dns_servers = f"{primary_dns};{secondary_dns};"
    else:
        dns_servers = f"{primary_dns};"

    storage_separate = config.get('storage_separate', False)
    mgmt_storage_ip = config.get('mgmt_storage_ip')
    storage_prefix = config.get('storage_prefix', 24)

    root_password = creds.get('root_password', 'changeme')
    user_password = creds.get('user_password', 'changeme')
    ssh_public_key = creds.get('ssh_public_key', '')

    eth0_config = f"""  - |
    cat > /etc/NetworkManager/system-connections/eth0.nmconnection << 'EOF'
    [connection]
    id=eth0
    type=ethernet
    interface-name=eth0
    autoconnect=true
    
    [ipv4]
    method=manual
    address1={mgmt_ip}/{mgmt_prefix}
    gateway={gateway}
    dns={dns_servers}
    
    [ipv6]
    method=disabled
    EOF
  - chmod 600 /etc/NetworkManager/system-connections/eth0.nmconnection
  - nmcli connection load /etc/NetworkManager/system-connections/eth0.nmconnection
  - nmcli connection delete "System eth0" || true"""

    eth1_config = ""
    if storage_separate and mgmt_storage_ip:
        eth1_config = f"""
  - |
    cat > /etc/NetworkManager/system-connections/eth1.nmconnection << 'EOF'
    [connection]
    id=eth1
    type=ethernet
    interface-name=eth1
    autoconnect=true
    
    [ipv4]
    method=manual
    address1={mgmt_storage_ip}/{storage_prefix}
    
    [ipv6]
    method=disabled
    EOF
  - chmod 600 /etc/NetworkManager/system-connections/eth1.nmconnection
  - nmcli connection load /etc/NetworkManager/system-connections/eth1.nmconnection
  - nmcli connection delete "System eth1" || true"""

    user_data = f"""#cloud-config

hostname: {vm_name}
fqdn: {vm_name}.cloud.local

# Set root password
chpasswd:
  list: |
    root:{root_password}
    cloudstack:{user_password}
  expire: False

# Users
users:
  - name: cloudstack
    sudo: ALL=(ALL) NOPASSWD:ALL
    groups: wheel
    shell: /bin/bash
    lock_passwd: false
    ssh_authorized_keys:
      - {ssh_public_key}

# Disable SSH password authentication — key-based auth only
ssh_pwauth: false

# Boot commands (run early, before networking/packages)
bootcmd:
  - setenforce 0
  - sed -i 's/^SELINUX=.*/SELINUX=disabled/' /etc/selinux/config
{eth0_config}{eth1_config}
  - mkdir -p /mnt/cidata
  - mount /dev/sr0 /mnt/cidata || true

# Configure local package repository from cloud-init ISO
yum_repos:
  local-packages:
    name: Local Packages Repository
    baseurl: file:///mnt/cidata/packages
    enabled: true
    gpgcheck: false
    priority: 1

# Package installation
packages:
  - python3
  - python3-pip
  - wget
  - curl
  - vim
  - net-tools
  - openssh-server

# Run commands (after packages)
runcmd:
  - systemctl enable sshd
  - systemctl start sshd
  - echo "Management server ready for Ansible configuration" > /var/log/cloud-init-complete.log

# Final message
final_message: "CloudStack Management Server cloud-init complete"
"""
    return user_data


def _original_generate_mysql_user_data(vm_name: str, config: Dict, creds: Dict) -> str:
    """Original f-string implementation of MySQL user-data generation."""

    if config.get('ha_mode'):
        mysql_ips = config.get('ha_mysql_ips', [])
        if mysql_ips:
            if '-' in vm_name and vm_name.split('-')[-1].isdigit():
                idx = int(vm_name.split('-')[-1]) - 1
                mysql_ip = mysql_ips[idx] if idx < len(mysql_ips) else mysql_ips[0]
            else:
                mysql_ip = mysql_ips[0]
        else:
            mysql_ip = resolve_mysql_ip(config)
    else:
        mysql_ip = resolve_mysql_ip(config)

    gateway = config.get('host_gw', '192.168.1.1')
    mgmt_prefix = config.get('host_prefix', 24)

    primary_dns = config.get('primary_dns', '8.8.8.8')
    secondary_dns = config.get('secondary_dns', '8.8.4.4')
    if secondary_dns:
        dns_servers = f"{primary_dns};{secondary_dns};"
    else:
        dns_servers = f"{primary_dns};"

    root_password = creds.get('root_password', 'changeme')
    user_password = creds.get('user_password', 'changeme')
    ssh_public_key = creds.get('ssh_public_key', '')

    user_data = f"""#cloud-config

hostname: {vm_name}
fqdn: {vm_name}.cloud.local

# Set root password
chpasswd:
  list: |
    root:{root_password}
    cloudstack:{user_password}
  expire: False

# Users
users:
  - name: cloudstack
    sudo: ALL=(ALL) NOPASSWD:ALL
    groups: wheel
    shell: /bin/bash
    lock_passwd: false
    ssh_authorized_keys:
      - {ssh_public_key}

# Disable SSH password authentication — key-based auth only
ssh_pwauth: false

# Boot commands (run early, before networking/packages)
bootcmd:
  - setenforce 0
  - sed -i 's/^SELINUX=.*/SELINUX=disabled/' /etc/selinux/config
  - |
    cat > /etc/NetworkManager/system-connections/eth0.nmconnection << 'EOF'
    [connection]
    id=eth0
    type=ethernet
    interface-name=eth0
    autoconnect=true
    
    [ipv4]
    method=manual
    address1={mysql_ip}/{mgmt_prefix}
    gateway={gateway}
    dns={dns_servers}
    
    [ipv6]
    method=disabled
    EOF
  - chmod 600 /etc/NetworkManager/system-connections/eth0.nmconnection
  - nmcli connection load /etc/NetworkManager/system-connections/eth0.nmconnection
  - nmcli connection delete "System eth0" || true
  - mkdir -p /mnt/cidata
  - mount /dev/sr0 /mnt/cidata || true

# Configure local package repository from cloud-init ISO
yum_repos:
  local-packages:
    name: Local Packages Repository
    baseurl: file:///mnt/cidata/packages
    enabled: true
    gpgcheck: false
    priority: 1

# Package installation
packages:
  - python3
  - python3-pip
  - wget
  - curl
  - vim
  - net-tools
  - openssh-server

# Run commands (after packages)
runcmd:
  - systemctl enable sshd
  - systemctl start sshd
  - echo "MySQL server ready for Ansible configuration" > /var/log/cloud-init-complete.log

# Final message
final_message: "CloudStack MySQL Database Server cloud-init complete"
"""
    return user_data


def _original_generate_default_user_data(vm_name: str, config: Dict, creds: Dict) -> str:
    """Original f-string implementation of default user-data generation."""

    user_password = creds.get('user_password', 'changeme')
    ssh_public_key = creds.get('ssh_public_key', '')

    user_data = f"""#cloud-config

hostname: {vm_name}

chpasswd:
  list: |
    cloudstack:{user_password}
  expire: False

users:
  - name: cloudstack
    sudo: ALL=(ALL) NOPASSWD:ALL
    groups: wheel
    shell: /bin/bash
    lock_passwd: false
    ssh_authorized_keys:
      - {ssh_public_key}

ssh_pwauth: true

bootcmd:
  - setenforce 0
  - sed -i 's/^SELINUX=.*/SELINUX=disabled/' /etc/selinux/config

packages:
  - python3
  - python3-pip
  - openssh-server

runcmd:
  - systemctl enable sshd
  - systemctl start sshd

final_message: "Cloud-init complete for {vm_name}"
"""
    return user_data
