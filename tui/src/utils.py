"""
Utility functions for CloudStack installer
"""

import os
import socket
import subprocess
import time
from typing import List

import psutil

from src.config import LOG_PATH


def log(message: str):
    """Simple logging to file"""
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    with open(LOG_PATH, "a") as f:
        timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
        f.write(f"[{timestamp}] {message}\n")


def get_hostname() -> str:
    """Get system hostname"""
    return socket.gethostname()


def get_ip() -> str:
    """Get primary IP address"""
    try:
        return socket.gethostbyname(socket.gethostname())
    except Exception:
        return "N/A"


def get_network_interfaces() -> List[str]:
    """Get list of available network interfaces"""
    interfaces = []
    try:
        net_if = psutil.net_if_addrs()
        for iface in net_if.keys():
            if iface != 'lo':  # Skip loopback
                interfaces.append(iface)
    except Exception as e:
        log(f"Failed to get network interfaces: {e}")
    return sorted(interfaces)


def get_network_interfaces_with_mac() -> List[dict]:
    """Get list of available network interfaces with MAC addresses.

    Returns a list of dicts with 'name', 'mac', and 'label' keys.
    'label' is a display string like "eno1 (aa:bb:cc:dd:ee:ff)".
    """
    interfaces = []
    try:
        net_if = psutil.net_if_addrs()
        for iface in sorted(net_if.keys()):
            if iface == 'lo':
                continue
            mac = ''
            for addr in net_if[iface]:
                if addr.family == psutil.AF_LINK:
                    mac = addr.address
                    break
            label = f"{iface} ({mac})" if mac else iface
            interfaces.append({'name': iface, 'mac': mac, 'label': label})
    except Exception as e:
        log(f"Failed to get network interfaces: {e}")
    return interfaces


def get_available_disks() -> List[dict]:
    """Get list of available disks (excluding the OS disk)"""
    disks = []
    try:
        # Get all disk partitions
        partitions = psutil.disk_partitions()
        
        # Find the OS disk (where / is mounted)
        os_disk = None
        for partition in partitions:
            if partition.mountpoint == '/':
                device = partition.device
                
                # Handle LVM devices (e.g., /dev/mapper/lv-root)
                if device.startswith('/dev/mapper/'):
                    # Get the physical volume backing this LVM
                    import subprocess
                    try:
                        # Get the volume group name
                        vg_result = subprocess.run(
                            ['lvs', '--noheadings', '-o', 'vg_name', device],
                            capture_output=True,
                            text=True
                        )
                        vg_name = vg_result.stdout.strip()
                        
                        if vg_name:
                            # Get the physical volume for this VG
                            pv_result = subprocess.run(
                                ['pvs', '--noheadings', '-o', 'pv_name', '-S', f'vg_name={vg_name}'],
                                capture_output=True,
                                text=True
                            )
                            pv_device = pv_result.stdout.strip()
                            
                            if pv_device:
                                # Extract base disk from PV (e.g., /dev/sda2 -> /dev/sda)
                                os_disk = pv_device.rstrip('0123456789')
                    except Exception as e:
                        log(f"Failed to resolve LVM device: {e}")
                        # Fallback: assume first disk is OS disk
                        os_disk = "/dev/sda"
                else:
                    # Regular partition (e.g., /dev/sda1 -> /dev/sda)
                    os_disk = device.rstrip('0123456789')
                break
        
        # Fallback if we couldn't determine OS disk
        if not os_disk:
            os_disk = "/dev/sda"
        
        # Get all block devices
        import subprocess
        result = subprocess.run(
            ['lsblk', '-d', '-n', '-o', 'NAME,SIZE,TYPE'],
            capture_output=True,
            text=True
        )
        
        for line in result.stdout.strip().split('\n'):
            parts = line.split()
            if len(parts) >= 3 and parts[2] == 'disk':
                device_name = f"/dev/{parts[0]}"
                device_size = parts[1]
                
                # Skip OS disk
                if os_disk and device_name == os_disk:
                    continue
                
                disks.append({
                    'device': device_name,
                    'size': device_size,
                    'label': f"{device_name} ({device_size})"
                })
    except Exception as e:
        log(f"Failed to get available disks: {e}")
    
    return disks



def apply_temporary_network(interface: str, ip_cidr: str, gateway: str) -> dict:
    """Temporarily configure a network interface with IP and default gateway.

    Uses `ip` commands to bring the interface up, assign the address, and
    add a default route.  This is meant to provide short-lived connectivity
    so the TUI can reach the management node during join mode.

    Args:
        interface: Network interface name (e.g., "eno1").
        ip_cidr: IP address with CIDR prefix (e.g., "192.168.1.50/24").
        gateway: Default gateway IP (e.g., "192.168.1.1").

    Returns:
        {"ok": True} on success, {"ok": False, "error": "..."} on failure.
    """
    commands = [
        ["ip", "link", "set", interface, "up"],
        ["ip", "addr", "add", ip_cidr, "dev", interface],
        ["ip", "route", "add", "default", "via", gateway, "dev", interface],
    ]
    for cmd in commands:
        try:
            subprocess.run(cmd, check=True, capture_output=True, text=True)
        except subprocess.CalledProcessError as exc:
            err = exc.stderr.strip() if exc.stderr else str(exc)
            # "RTNETLINK answers: File exists" is harmless (route already present)
            if "File exists" in err:
                continue
            log(f"apply_temporary_network failed: {' '.join(cmd)} -> {err}")
            return {"ok": False, "error": f"{' '.join(cmd)}: {err}"}
        except FileNotFoundError:
            return {"ok": False, "error": "ip command not found"}
    log(f"Temporary network applied: {interface} {ip_cidr} gw {gateway}")
    return {"ok": True}


def remove_temporary_network(interface: str, ip_cidr: str, gateway: str) -> dict:
    """Remove the temporary network configuration applied by apply_temporary_network.

    Args:
        interface: Network interface name.
        ip_cidr: IP address with CIDR prefix.
        gateway: Default gateway IP.

    Returns:
        {"ok": True} on success, {"ok": False, "error": "..."} on failure.
    """
    commands = [
        ["ip", "route", "del", "default", "via", gateway, "dev", interface],
        ["ip", "addr", "del", ip_cidr, "dev", interface],
    ]
    for cmd in commands:
        try:
            subprocess.run(cmd, check=True, capture_output=True, text=True)
        except subprocess.CalledProcessError as exc:
            err = exc.stderr.strip() if exc.stderr else str(exc)
            # Ignore "not found" errors during cleanup
            if "No such process" in err or "Cannot find" in err:
                continue
            log(f"remove_temporary_network warning: {' '.join(cmd)} -> {err}")
        except FileNotFoundError:
            pass
    log(f"Temporary network removed: {interface} {ip_cidr} gw {gateway}")
    return {"ok": True}
