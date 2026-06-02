"""
Configuration management for VController
"""

import os
import yaml
import logging
from typing import Dict, Optional
from enum import Enum

# Paths
CONFIG_PATH = "/etc/cloudstack/config.yaml"
STATE_PATH = "/var/lib/vcontroller/state.yaml"
LOG_PATH = "/var/log/vcontroller.log"
IMAGE_PATH = "/var/lib/vcontroller/images"
VM_BASE_PATH = "/var/lib/libvirt/images"
SYSTEM_RESERVED_MOUNT = "/mnt/system_reserved"
MACHINE_IMAGES_PATH = "/opt/machine-images"
OFFLINE_PACKAGES_PATH = "/var/lib/vcontroller/offline-packages"

# Rocky Linux cloud image
ROCKY_IMAGE_URL = "https://dl.rockylinux.org/pub/rocky/9/images/x86_64/Rocky-9-GenericCloud-Base.latest.x86_64.qcow2"
ROCKY_IMAGE_NAME = "rocky-9-base.qcow2"
ROCKY_IMAGE_CHECKSUM_URL = "https://dl.rockylinux.org/pub/rocky/9/images/x86_64/CHECKSUM"

# VM Configuration
VM_MEMORY_MANAGEMENT_LOW = 2048  # MB
VM_MEMORY_MANAGEMENT_HIGH = 8192  # MB
VM_MEMORY_MYSQL_LOW = 2048  # MB
VM_MEMORY_MYSQL_HIGH = 4096  # MB
VM_MEMORY_THRESHOLD_LOW = 8  # GB available for low memory allocation
VM_MEMORY_THRESHOLD_HIGH = 12  # GB available for high memory allocation

# CPU Configuration
VM_CPU_MANAGEMENT_MIN = 4  # Minimum CPUs for management VM
VM_CPU_MYSQL_MIN = 4  # Minimum CPUs for MySQL VM
VM_CPU_THRESHOLD_LOW = 8  # Total CPUs for low allocation
VM_CPU_THRESHOLD_HIGH = 16  # Total CPUs for high allocation

# Timeouts (configurable)
NODE_DISCOVERY_TIMEOUT = int(os.getenv('NODE_DISCOVERY_TIMEOUT', '30'))  # seconds
VM_READY_TIMEOUT = int(os.getenv('VM_READY_TIMEOUT', '300'))  # seconds
VM_READY_CHECK_INTERVAL = int(os.getenv('VM_READY_CHECK_INTERVAL', '10'))  # seconds
ANSIBLE_RETRY_COUNT = int(os.getenv('ANSIBLE_RETRY_COUNT', '3'))
ANSIBLE_RETRY_DELAY = int(os.getenv('ANSIBLE_RETRY_DELAY', '30'))  # seconds


class LogLevel(Enum):
    """Log levels"""
    DEBUG = logging.DEBUG
    INFO = logging.INFO
    WARNING = logging.WARNING
    ERROR = logging.ERROR
    CRITICAL = logging.CRITICAL


# Initialize logging
def setup_logging(level: LogLevel = LogLevel.INFO):
    """Setup logging with proper levels"""
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    
    logging.basicConfig(
        level=level.value,
        format='[%(asctime)s] [%(levelname)s] %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S',
        handlers=[
            logging.FileHandler(LOG_PATH),
            logging.StreamHandler()
        ]
    )


def load_config() -> Optional[Dict]:
    """Load CloudStack configuration from TUI.

    Returns the parsed dict, or *None* when the file does not exist or
    cannot be read.  If the file exists but ``yaml.safe_load`` returns
    ``None`` (empty / mid-write), we retry once after a short delay to
    handle the race where the file watcher fires while ``save_config``
    is still writing.
    """
    try:
        if not os.path.exists(CONFIG_PATH):
            return None

        with open(CONFIG_PATH) as f:
            data = yaml.safe_load(f)

        if data is not None:
            return data

        # File exists but parsed as empty — likely caught mid-write.
        # Wait briefly and retry once.
        import time
        time.sleep(0.3)
        with open(CONFIG_PATH) as f:
            data = yaml.safe_load(f)

        return data  # may still be None, caller handles that
    except Exception as e:
        logging.error(f"Error loading config: {e}")
    return None


def save_config(config: Dict) -> bool:
    """Save CloudStack configuration back to config file (atomic write).

    Writes to a temporary file in the same directory, then renames it
    over the target.  This prevents the file watcher from seeing a
    truncated / empty file mid-write.
    """
    import tempfile
    try:
        config_dir = os.path.dirname(CONFIG_PATH)
        os.makedirs(config_dir, exist_ok=True)

        # Write to a temp file, then atomically rename
        fd, tmp_path = tempfile.mkstemp(dir=config_dir, suffix='.tmp')
        try:
            with os.fdopen(fd, 'w') as f:
                yaml.dump(config, f, default_flow_style=False)
            os.replace(tmp_path, CONFIG_PATH)
        except BaseException:
            # Clean up temp file on any failure
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
        return True
    except Exception as e:
        logging.error(f"Error saving config: {e}")
        return False


def load_state() -> Dict:
    """Load VController state"""
    try:
        if os.path.exists(STATE_PATH):
            with open(STATE_PATH) as f:
                return yaml.safe_load(f) or {}
    except Exception as e:
        logging.debug(f"Error loading state: {e}")
    return {}


def save_state(state: Dict) -> bool:
    """Save VController state (atomic write)."""
    import tempfile
    try:
        state_dir = os.path.dirname(STATE_PATH)
        os.makedirs(state_dir, exist_ok=True)

        fd, tmp_path = tempfile.mkstemp(dir=state_dir, suffix='.tmp')
        try:
            with os.fdopen(fd, 'w') as f:
                yaml.dump(state, f, default_flow_style=False)
            os.replace(tmp_path, STATE_PATH)
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
        return True
    except Exception as e:
        logging.error(f"Error saving state: {e}")
        return False


def get_is_master(config: Optional[Dict] = None) -> bool:
    """Read the ``is_master`` flag from the supplied (or on-disk) config.

    Returns True when the node is the coordinator, False otherwise.
    If the key is missing, falls back to deriving the value from ``mode``:
      mode=create → True, mode=join → False.
    """
    if config is None:
        config = load_config() or {}

    if 'is_master' in config:
        return bool(config['is_master'])

    # Fallback: derive from mode
    mode = config.get('mode', '')
    return mode == 'create'


def set_is_master(is_master: bool, config: Optional[Dict] = None) -> bool:
    """Write ``is_master`` into the config dict and persist to disk.

    If *config* is None the current on-disk config is loaded first.
    Returns True on successful save, False otherwise.
    """
    if config is None:
        config = load_config() or {}

    config['is_master'] = is_master
    return save_config(config)


def set_is_master_from_mode(mode: str, config: Optional[Dict] = None) -> bool:
    """Convenience: set ``is_master`` based on the cluster mode.

    mode=create → is_master=True  (Req 1.3)
    mode=join   → is_master=False (Req 1.4)

    Returns True on successful save, False on failure or unknown mode.
    """
    if mode == 'create':
        return set_is_master(True, config)
    elif mode == 'join':
        return set_is_master(False, config)
    else:
        logging.warning(f"set_is_master_from_mode: unknown mode '{mode}', is_master not set")
        return False


def resolve_mysql_ip(config: dict) -> str:
    """Resolve MySQL IP from config using the standard fallback chain.

    Standalone mode fallback chain:
      1. config['mysql_ip'] if present
      2. config['db_host'] if present and not localhost/127.0.0.1
      3. config['mgmt_ip'] last octet + 1

    HA mode:
      1. First entry from config['ha_mysql_ips'] if present
      2. First entry from config['ha_storage_ips'] if present
      3. Fallback '192.168.1.11'

    Raises:
        ValueError: If mgmt_ip is malformed when used as last-resort fallback.
    """
    if config.get('ha_mode'):
        ha_mysql_ips = config.get('ha_mysql_ips')
        if ha_mysql_ips:
            return ha_mysql_ips[0]
        ha_storage_ips = config.get('ha_storage_ips')
        if ha_storage_ips:
            return ha_storage_ips[0]
        return '192.168.1.11'

    # Standalone mode
    mysql_ip = config.get('mysql_ip')
    if mysql_ip:
        return mysql_ip

    db_host = config.get('db_host', '')
    if db_host and db_host != 'localhost' and db_host != '127.0.0.1':
        return db_host

    # Last resort: mgmt_ip last octet + 1
    mgmt_ip = config.get('mgmt_ip', '192.168.1.10')
    try:
        parts = mgmt_ip.split('.')
        if len(parts) != 4:
            raise ValueError(f"Malformed mgmt_ip: '{mgmt_ip}' is not a valid dotted-quad IP address")
        parts[-1] = str(int(parts[-1]) + 1)
        return '.'.join(parts)
    except (ValueError, IndexError) as exc:
        if isinstance(exc, ValueError) and 'Malformed mgmt_ip' in str(exc):
            raise
        raise ValueError(
            f"Malformed mgmt_ip: '{mgmt_ip}' is not a valid dotted-quad IP address"
        ) from exc


def log(message: str, level: LogLevel = LogLevel.INFO):
    """Logging function with levels (backward compatible)"""
    if level == LogLevel.DEBUG:
        logging.debug(message)
    elif level == LogLevel.INFO:
        logging.info(message)
    elif level == LogLevel.WARNING:
        logging.warning(message)
    elif level == LogLevel.ERROR:
        logging.error(message)
    elif level == LogLevel.CRITICAL:
        logging.critical(message)
    else:
        logging.info(message)


def get_vm_base_path(config: Optional[Dict] = None) -> str:
    """Return the base directory for CloudStack VM disk images.

    When shared storage is configured and mounted at SYSTEM_RESERVED_MOUNT,
    returns that path. For NFS and Ceph backends the shared mount is
    mandatory — an error is raised if it is not available.  The local
    backend falls back to VM_BASE_PATH (/var/lib/libvirt/images).

    Args:
        config: Optional config dict. If None, loaded from disk.

    Returns:
        Absolute path to the VM disk directory.

    Raises:
        RuntimeError: If the storage backend requires shared storage but
            the system_reserved mount is not available.
    """
    if config is None:
        config = load_config() or {}

    storage_backend = config.get('storage_backend', '')

    # If system_reserved is mounted, always prefer it
    if os.path.ismount(SYSTEM_RESERVED_MOUNT):
        return SYSTEM_RESERVED_MOUNT

    # Shared backends MUST use system_reserved — never fall back to local
    if storage_backend in ('nfs', 'ceph'):
        raise RuntimeError(
            f"Storage backend '{storage_backend}' requires shared storage "
            f"at {SYSTEM_RESERVED_MOUNT} but it is not mounted. "
            f"Run setup_system_reserved_storage() first."
        )

    return VM_BASE_PATH


def setup_system_reserved_storage(config: Dict) -> bool:
    """Mount the system_reserved shared storage for CloudStack VM disks.

    - NFS backend: mounts nfs_server:<nfs_system_reserved_path> → /mnt/system_reserved
    - Ceph backend: creates CephFS /system_reserved directory, mounts via ceph-fuse
      or kernel mount → /mnt/system_reserved

    The mount is added to /etc/fstab for persistence across reboots.

    Args:
        config: The cluster configuration dictionary.

    Returns:
        True if mount succeeded or already mounted, False on failure.
    """
    import subprocess

    if os.path.ismount(SYSTEM_RESERVED_MOUNT):
        logging.info(f"System reserved storage already mounted at {SYSTEM_RESERVED_MOUNT}")
        return True

    storage_backend = config.get('storage_backend', '')
    os.makedirs(SYSTEM_RESERVED_MOUNT, exist_ok=True)

    if storage_backend == 'nfs':
        return _mount_nfs_system_reserved(config)
    elif storage_backend == 'ceph':
        return _mount_ceph_system_reserved(config)
    else:
        logging.info(f"Storage backend '{storage_backend}' does not use shared system_reserved mount")
        return True


def _mount_nfs_system_reserved(config: Dict) -> bool:
    """Mount NFS system_reserved export."""
    import subprocess

    nfs_server = config.get('nfs_server_ip', '')
    if not nfs_server:
        logging.error("No nfs_server_ip configured, cannot mount system_reserved")
        return False

    nfs_export = f"{nfs_server}:{config.get('nfs_system_reserved_path', '/export/system_reserved')}"
    mount_opts = "rw,hard,intr,nofail,_netdev,rsize=1048576,wsize=1048576,retry=3"

    logging.info(f"Mounting NFS system_reserved: {nfs_export} → {SYSTEM_RESERVED_MOUNT}")

    try:
        # Add to fstab for persistence
        _add_fstab_entry(nfs_export, SYSTEM_RESERVED_MOUNT, 'nfs', mount_opts)

        # Reload systemd so it picks up the new fstab entry, then mount
        # via systemd.  Using 'systemctl start' instead of 'mount -a'
        # ensures the mount is tracked by systemd — otherwise df won't
        # show it and libvirt (which queries systemd) can't access it.
        subprocess.run(
            ['/usr/bin/systemctl', 'daemon-reload'],
            check=True, capture_output=True, text=True, timeout=30,
        )
        subprocess.run(
            ['/usr/bin/systemctl', 'start', 'mnt-system_reserved.mount'],
            check=True, capture_output=True, text=True, timeout=60,
        )

        if os.path.ismount(SYSTEM_RESERVED_MOUNT):
            logging.info(f"✓ NFS system_reserved mounted at {SYSTEM_RESERVED_MOUNT}")
            return True
        else:
            logging.error(f"mount -a succeeded but {SYSTEM_RESERVED_MOUNT} is not mounted")
            return False
    except subprocess.CalledProcessError as e:
        logging.error(f"Failed to mount NFS system_reserved: {e.stderr}")
        return False
    except Exception as e:
        logging.error(f"Error mounting NFS system_reserved: {e}")
        return False


def _mount_ceph_system_reserved(config: Dict) -> bool:
    """Create CephFS directory and mount it for system_reserved."""
    import subprocess

    # Determine Ceph monitor address
    ceph_mon_ip = config.get('host_ip', '').split('/')[0]
    if config.get('storage_separate') and config.get('storage_ip'):
        ceph_mon_ip = config['storage_ip'].split('/')[0]

    logging.info(f"Setting up CephFS system_reserved (monitor: {ceph_mon_ip})")

    try:
        # Ensure the /system_reserved directory exists on CephFS
        # First check if CephFS is available
        result = subprocess.run(
            ['ceph', 'fs', 'ls', '--format=json'],
            capture_output=True, text=True, timeout=15,
        )
        if result.returncode != 0:
            logging.error("CephFS not available, cannot create system_reserved")
            return False

        # Get the admin secret for mounting
        secret_result = subprocess.run(
            ['ceph', 'auth', 'get-key', 'client.admin'],
            capture_output=True, text=True, timeout=10,
        )
        if secret_result.returncode != 0:
            logging.error("Cannot get Ceph admin key")
            return False
        admin_secret = secret_result.stdout.strip()

        # Mount CephFS root temporarily to create the directory
        tmp_mount = "/tmp/cephfs_root"
        os.makedirs(tmp_mount, exist_ok=True)

        subprocess.run(
            ['mount', '-t', 'ceph', f'{ceph_mon_ip}:6789:/', tmp_mount,
             '-o', f'name=admin,secret={admin_secret}'],
            check=True, capture_output=True, text=True, timeout=30,
        )

        # Create /system_reserved directory
        sr_path = os.path.join(tmp_mount, 'system_reserved')
        os.makedirs(sr_path, exist_ok=True)
        logging.info("✓ Created /system_reserved directory on CephFS")

        # Unmount temporary root
        subprocess.run(['umount', tmp_mount], capture_output=True, timeout=10)
        os.rmdir(tmp_mount)

        # Write secretfile for fstab (inline secrets not supported)
        secret_file = "/etc/ceph/admin.secret"
        if not os.path.exists(secret_file):
            fd = os.open(secret_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                os.write(fd, admin_secret.encode())
            finally:
                os.close(fd)

        # Add to fstab, then mount via systemd so the mount is tracked
        # properly (visible in df, accessible to libvirt).
        fstab_opts = f"name=admin,secretfile={secret_file},_netdev"
        _add_fstab_entry(
            f'{ceph_mon_ip}:6789:/system_reserved',
            SYSTEM_RESERVED_MOUNT, 'ceph', fstab_opts
        )

        subprocess.run(
            ['/usr/bin/systemctl', 'daemon-reload'],
            check=True, capture_output=True, text=True, timeout=30,
        )
        subprocess.run(
            ['/usr/bin/systemctl', 'start', 'mnt-system_reserved.mount'],
            check=True, capture_output=True, text=True, timeout=60,
        )

        if os.path.ismount(SYSTEM_RESERVED_MOUNT):
            logging.info(f"✓ CephFS system_reserved mounted at {SYSTEM_RESERVED_MOUNT}")
            return True
        else:
            logging.error(f"systemctl start succeeded but {SYSTEM_RESERVED_MOUNT} is not mounted")
            return False
    except subprocess.CalledProcessError as e:
        logging.error(f"Failed to mount CephFS system_reserved: {e.stderr if e.stderr else e}")
        return False
    except Exception as e:
        logging.error(f"Error setting up CephFS system_reserved: {e}")
        return False





def _add_fstab_entry(device: str, mount_point: str, fs_type: str, options: str):
    """Add a mount entry to /etc/fstab if not already present."""
    fstab_line = f"{device} {mount_point} {fs_type} {options} 0 0"
    try:
        existing = ""
        if os.path.exists("/etc/fstab"):
            with open("/etc/fstab", "r") as f:
                existing = f.read()

        if mount_point in existing:
            logging.info(f"fstab entry for {mount_point} already exists")
            return

        with open("/etc/fstab", "a") as f:
            f.write(f"\n# CloudStack system_reserved storage\n{fstab_line}\n")
        logging.info(f"Added fstab entry: {fstab_line}")
    except Exception as e:
        logging.warning(f"Failed to update fstab: {e}")
