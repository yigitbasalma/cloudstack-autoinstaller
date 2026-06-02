"""
Credential management for VMs
"""

import os
import secrets
import string
import subprocess
import logging
import glob
from typing import Dict, List, Tuple

from . import audit_logger

# Paths for storing credentials
CREDENTIALS_DIR = "/var/lib/vcontroller/credentials"
SSH_KEY_PATH = os.path.join(CREDENTIALS_DIR, "vcontroller_rsa")
SSH_PUB_KEY_PATH = os.path.join(CREDENTIALS_DIR, "vcontroller_rsa.pub")
PASSWORDS_FILE = os.path.join(CREDENTIALS_DIR, "passwords.txt")

ROOT_SSH_DIR = os.path.expanduser("~root/.ssh")
ROOT_AUTHORIZED_KEYS = os.path.join(ROOT_SSH_DIR, "authorized_keys")
ROOT_SSH_CONFIG = os.path.join(ROOT_SSH_DIR, "config")


def _install_local_authorized_key(public_key: str):
    """Add the vcontroller public key to root's authorized_keys."""
    try:
        os.makedirs(ROOT_SSH_DIR, mode=0o700, exist_ok=True)

        # Check if already present
        if os.path.exists(ROOT_AUTHORIZED_KEYS):
            with open(ROOT_AUTHORIZED_KEYS, 'r') as f:
                if public_key in f.read():
                    return

        with open(ROOT_AUTHORIZED_KEYS, 'a') as f:
            f.write(f"\n{public_key}\n")
        os.chmod(ROOT_AUTHORIZED_KEYS, 0o600)
        logging.info("Installed vcontroller public key into root authorized_keys")
    except Exception as e:
        logging.warning(f"Failed to install public key into authorized_keys: {e}")


def _install_ssh_config():
    """Add an SSH config entry so openssh uses the vcontroller key by default."""
    marker = "# vcontroller-managed"
    config_block = f"""\n{marker}
Host *
    IdentityFile {SSH_KEY_PATH}
    StrictHostKeyChecking accept-new
    UserKnownHostsFile /var/lib/vcontroller/credentials/known_hosts
{marker}-end
"""
    try:
        os.makedirs(ROOT_SSH_DIR, mode=0o700, exist_ok=True)

        # Check if already present
        if os.path.exists(ROOT_SSH_CONFIG):
            with open(ROOT_SSH_CONFIG, 'r') as f:
                if marker in f.read():
                    return

        with open(ROOT_SSH_CONFIG, 'a') as f:
            f.write(config_block)
        os.chmod(ROOT_SSH_CONFIG, 0o600)
        logging.info("Installed vcontroller SSH client config")
    except Exception as e:
        logging.warning(f"Failed to install SSH config: {e}")


def generate_password(length: int = 24, alphanumeric_only: bool = True) -> str:
    """Generate a secure random password
    
    Args:
        length: Password length
        alphanumeric_only: If True, only use alphanumeric characters (safer for YAML/shell)
    """
    if alphanumeric_only:
        alphabet = string.ascii_letters + string.digits
    else:
        # Avoid problematic special characters
        alphabet = string.ascii_letters + string.digits + "-_"
    
    password = ''.join(secrets.choice(alphabet) for _ in range(length))
    return password


def generate_ssh_key() -> Tuple[str, str]:
    """Generate SSH key pair for VM access"""
    
    os.makedirs(CREDENTIALS_DIR, exist_ok=True)
    
    # Check if key already exists
    if os.path.exists(SSH_KEY_PATH) and os.path.exists(SSH_PUB_KEY_PATH):
        logging.info(f"SSH key already exists: {SSH_KEY_PATH}")
        with open(SSH_PUB_KEY_PATH, 'r') as f:
            public_key = f.read().strip()
        # Ensure local authorized_keys and ssh config are set up
        _install_local_authorized_key(public_key)
        _install_ssh_config()
        return SSH_KEY_PATH, public_key
    
    # Generate new SSH key
    logging.info("Generating new SSH key pair...")
    try:
        subprocess.run([
            'ssh-keygen',
            '-t', 'rsa',
            '-b', '4096',
            '-f', SSH_KEY_PATH,
            '-N', '',  # No passphrase
            '-C', 'vcontroller@cloudstack'
        ], check=True, capture_output=True)
        
        # Set proper permissions
        os.chmod(SSH_KEY_PATH, 0o600)
        os.chmod(SSH_PUB_KEY_PATH, 0o644)
        
        # Read public key
        with open(SSH_PUB_KEY_PATH, 'r') as f:
            public_key = f.read().strip()
        
        # Install public key into root's authorized_keys so other nodes
        # can SSH into this machine passwordlessly after receiving the key
        _install_local_authorized_key(public_key)

        # Configure SSH client to use this key by default
        _install_ssh_config()

        logging.info(f"SSH key generated: {SSH_KEY_PATH}")
        return SSH_KEY_PATH, public_key
        
    except subprocess.CalledProcessError as e:
        logging.error(f"Failed to generate SSH key: {e}")
        raise


def get_or_create_vm_credentials(vm_name: str) -> Dict[str, str]:
    """Get or create credentials for a VM"""
    
    os.makedirs(CREDENTIALS_DIR, exist_ok=True)
    
    # Load existing credentials
    credentials = load_credentials()
    
    # Check if credentials exist for this VM
    if vm_name in credentials:
        logging.info(f"Using existing credentials for {vm_name}")
        return credentials[vm_name]
    
    # Generate new credentials
    logging.info(f"Generating new credentials for {vm_name}")
    
    # Generate passwords (alphanumeric only for safety)
    root_password = generate_password(24, alphanumeric_only=True)
    user_password = generate_password(24, alphanumeric_only=True)
    mysql_root_password = generate_password(32, alphanumeric_only=True)
    mysql_cloud_password = generate_password(32, alphanumeric_only=True)
    
    # Generate SSH key (shared across all VMs)
    ssh_key_path, ssh_public_key = generate_ssh_key()
    
    vm_creds = {
        'vm_name': vm_name,
        'root_password': root_password,
        'user_password': user_password,
        'mysql_root_password': mysql_root_password,
        'mysql_cloud_password': mysql_cloud_password,
        'ssh_key_path': ssh_key_path,
        'ssh_public_key': ssh_public_key
    }
    
    # Save credentials
    credentials[vm_name] = vm_creds
    save_credentials(credentials)
    
    return vm_creds


def load_credentials() -> Dict[str, Dict]:
    """Load all VM credentials from file"""
    
    if not os.path.exists(PASSWORDS_FILE):
        return {}
    
    credentials = {}
    
    try:
        with open(PASSWORDS_FILE, 'r') as f:
            current_vm = None
            for line in f:
                line = line.strip()
                if not line or line.startswith('#'):
                    continue
                
                if line.startswith('[') and line.endswith(']'):
                    # VM section header
                    current_vm = line[1:-1]
                    credentials[current_vm] = {'vm_name': current_vm}
                elif '=' in line and current_vm:
                    # Key-value pair
                    key, value = line.split('=', 1)
                    credentials[current_vm][key.strip()] = value.strip()
        
        return credentials
        
    except Exception as e:
        logging.error(f"Error loading credentials: {e}")
        return {}


def save_credentials(credentials: Dict[str, Dict]):
    """Save all VM credentials to file"""
    
    os.makedirs(CREDENTIALS_DIR, exist_ok=True)
    
    try:
        with open(PASSWORDS_FILE, 'w') as f:
            f.write("# VController VM Credentials\n")
            f.write("# Generated automatically - DO NOT EDIT MANUALLY\n")
            f.write("# Keep this file secure!\n")
            f.write("# WARNING: Passwords are stored in plain text\n\n")
            
            for vm_name, creds in credentials.items():
                f.write(f"[{vm_name}]\n")
                for key, value in creds.items():
                    if key != 'vm_name':
                        f.write(f"{key}={value}\n")
                f.write("\n")
        
        # Set restrictive permissions
        os.chmod(PASSWORDS_FILE, 0o600)
        
        logging.info(f"Credentials saved to: {PASSWORDS_FILE}")
        
    except Exception as e:
        logging.error(f"Error saving credentials: {e}")
        raise


def get_ssh_public_key() -> str:
    """Get the SSH public key for VM access"""
    
    if os.path.exists(SSH_PUB_KEY_PATH):
        with open(SSH_PUB_KEY_PATH, 'r') as f:
            return f.read().strip()
    
    # Generate if doesn't exist
    _, public_key = generate_ssh_key()
    return public_key


def get_ssh_private_key_path() -> str:
    """Get the path to SSH private key"""
    
    if not os.path.exists(SSH_KEY_PATH):
        generate_ssh_key()
    
    return SSH_KEY_PATH


def get_vm_password(vm_name: str, password_type: str = 'user_password') -> str:
    """Get a specific password for a VM"""
    
    credentials = load_credentials()
    
    if vm_name in credentials and password_type in credentials[vm_name]:
        return credentials[vm_name][password_type]
    
    # Generate if doesn't exist
    vm_creds = get_or_create_vm_credentials(vm_name)
    return vm_creds.get(password_type, '')


def get_or_create_host_credentials() -> Dict[str, str]:
    """Get or create credentials for the cloudstack user on host machines.
    
    This generates a single strong password shared across all hosts,
    stored under the [host-cloudstack] section in the passwords file.
    """
    os.makedirs(CREDENTIALS_DIR, exist_ok=True)
    
    credentials = load_credentials()
    section = 'host-cloudstack'
    
    if section in credentials and credentials[section].get('password'):
        logging.info("Using existing host cloudstack credentials")
        return credentials[section]
    
    logging.info("Generating new host cloudstack credentials")
    
    password = generate_password(24, alphanumeric_only=True)
    ssh_key_path, ssh_public_key = generate_ssh_key()
    
    host_creds = {
        'vm_name': section,
        'username': 'cloudstack',
        'password': password,
        'ssh_key_path': ssh_key_path,
        'ssh_public_key': ssh_public_key
    }
    
    credentials[section] = host_creds
    save_credentials(credentials)
    
    return host_creds


def get_host_cloudstack_password() -> str:
    """Get the cloudstack host user password (generate if needed)"""
    creds = get_or_create_host_credentials()
    return creds.get('password', '')


def get_mysql_credentials(vm_name: str = 'cloudstack-mysql') -> Dict[str, str]:
    """Get MySQL credentials"""
    
    credentials = load_credentials()
    
    if vm_name in credentials:
        return {
            'root_password': credentials[vm_name].get('mysql_root_password', ''),
            'cloud_password': credentials[vm_name].get('mysql_cloud_password', '')
        }
    
    # Generate if doesn't exist
    vm_creds = get_or_create_vm_credentials(vm_name)
    return {
        'root_password': vm_creds.get('mysql_root_password', ''),
        'cloud_password': vm_creds.get('mysql_cloud_password', '')
    }


def display_credentials_summary():
    """Display a summary of all credentials (for admin reference)"""
    
    credentials = load_credentials()
    
    print("\n" + "="*60)
    print("VController Credentials Summary")
    print("="*60)
    print(f"\nCredentials stored in: {PASSWORDS_FILE}")
    print(f"SSH private key: {SSH_KEY_PATH}")
    print(f"SSH public key: {SSH_PUB_KEY_PATH}")
    
    # Host user
    if 'host-cloudstack' in credentials:
        host_creds = credentials['host-cloudstack']
        print("\nHost User (all hypervisors):")
        print(f"  Username: cloudstack")
        print(f"  Password: {host_creds.get('password', 'N/A')}")
    
    print("\nVirtual Machines:")
    
    for vm_name in sorted(credentials.keys()):
        if vm_name == 'host-cloudstack':
            continue  # Already displayed above
        print(f"\n  {vm_name}:")
        print(f"    User: cloudstack")
        print(f"    Password: {credentials[vm_name].get('user_password', 'N/A')}")
        
        if 'mysql' in vm_name.lower():
            print(f"    MySQL root password: {credentials[vm_name].get('mysql_root_password', 'N/A')}")
            print(f"    MySQL cloud password: {credentials[vm_name].get('mysql_cloud_password', 'N/A')}")
    
    print("\n" + "="*60)
    print("IMPORTANT: Keep these credentials secure!")
    print("="*60 + "\n")


def distribute_credentials_to_node(target_ip: str, ssh_user: str = "root",
                                   ssh_port: int = 22) -> bool:
    """Copy the entire credentials directory to a new node via scp.

    This enables passwordless SSH from the master to the new node and
    ensures all nodes share the same vcontroller credentials (SSH keys,
    passwords file).

    The function:
      1. Copies the local credentials directory to the target node.
      2. Installs the public key into the target's authorized_keys so
         subsequent SSH/SCP from master is passwordless.

    Args:
        target_ip: IP address of the new node.
        ssh_user: Remote user (default ``root``).
        ssh_port: Remote SSH port (default ``22``).

    Returns:
        True on success, False on failure.
    """
    if not os.path.isdir(CREDENTIALS_DIR):
        logging.error(f"Credentials directory does not exist: {CREDENTIALS_DIR}")
        return False

    if not os.path.exists(SSH_KEY_PATH):
        logging.error(f"SSH private key not found: {SSH_KEY_PATH}")
        return False

    known_hosts = os.path.join(CREDENTIALS_DIR, "known_hosts")
    ssh_opts = [
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", f"UserKnownHostsFile={known_hosts}",
        "-o", "ConnectTimeout=10",
        "-i", SSH_KEY_PATH,
        "-p", str(ssh_port),
    ]
    scp_opts = [
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", f"UserKnownHostsFile={known_hosts}",
        "-o", "ConnectTimeout=10",
        "-i", SSH_KEY_PATH,
        "-P", str(ssh_port),
    ]

    remote_dest = f"{ssh_user}@{target_ip}"

    try:
        # 1. Ensure the remote credentials directory exists
        logging.info(f"Creating credentials directory on {target_ip}...")
        subprocess.run(
            ["ssh"] + ssh_opts + [remote_dest,
             f"mkdir -p {CREDENTIALS_DIR}"],
            check=True, capture_output=True, timeout=30,
        )

        # 2. Copy all credential files to the target node
        logging.info(f"Copying credentials to {target_ip}:{CREDENTIALS_DIR}...")
        src_files = [
            f for f in glob.glob(os.path.join(CREDENTIALS_DIR, "*"))
            if os.path.isfile(f)
        ]
        if not src_files:
            logging.warning("No files found in credentials directory")
            return False

        subprocess.run(
            ["scp"] + scp_opts + src_files +
            [f"{remote_dest}:{CREDENTIALS_DIR}/"],
            check=True, capture_output=True, timeout=60,
        )

        # 3. Fix permissions on the remote side
        logging.info(f"Setting permissions on {target_ip}...")
        subprocess.run(
            ["ssh"] + ssh_opts + [remote_dest,
             f"chmod 600 {SSH_KEY_PATH} {PASSWORDS_FILE} 2>/dev/null; "
             f"chmod 644 {SSH_PUB_KEY_PATH} 2>/dev/null; "
             "true"],
            check=True, capture_output=True, timeout=30,
        )

        # 4. Install public key into authorized_keys on the target
        logging.info(f"Installing public key on {target_ip}...")
        pub_key = get_ssh_public_key()
        subprocess.run(
            ["ssh"] + ssh_opts + [remote_dest,
             f"mkdir -p ~/.ssh && chmod 700 ~/.ssh && "
             f"grep -qF '{pub_key}' ~/.ssh/authorized_keys 2>/dev/null || "
             f"echo '{pub_key}' >> ~/.ssh/authorized_keys && "
             f"chmod 600 ~/.ssh/authorized_keys"],
            check=True, capture_output=True, timeout=30,
        )

        logging.info(f"✓ Credentials distributed to {target_ip}")
        audit_logger.log_event(
            "credential_distribution", target_ip, "success",
            f"Credentials distributed to {target_ip}"
        )
        return True

    except subprocess.TimeoutExpired:
        logging.error(f"Timeout distributing credentials to {target_ip}")
        audit_logger.log_event(
            "credential_distribution", target_ip, "failure",
            f"Timeout distributing credentials to {target_ip}"
        )
        return False
    except subprocess.CalledProcessError as e:
        logging.error(
            f"Failed to distribute credentials to {target_ip}: "
            f"{e.stderr.decode() if e.stderr else e}"
        )
        audit_logger.log_event(
            "credential_distribution", target_ip, "failure",
            f"Failed to distribute credentials to {target_ip}: "
            f"{e.stderr.decode() if e.stderr else e}"
        )
        return False


def distribute_credentials_to_nodes(target_ips: List[str],
                                    ssh_user: str = "root",
                                    ssh_port: int = 22) -> Dict[str, bool]:
    """Distribute credentials to multiple nodes.

    Args:
        target_ips: List of node IP addresses.
        ssh_user: Remote user.
        ssh_port: Remote SSH port.

    Returns:
        Dict mapping each IP to success/failure.
    """
    results = {}
    for ip in target_ips:
        results[ip] = distribute_credentials_to_node(ip, ssh_user, ssh_port)
    return results
