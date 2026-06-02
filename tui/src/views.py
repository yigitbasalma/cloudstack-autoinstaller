"""
Dashboard views for CloudStack installer
"""

import curses
import time
from typing import Dict

import psutil

from src.ui_components import safe_addstr, show_message
from src.utils import get_hostname, get_ip
from src.config import save_config


def view_configuration(stdscr, config: Dict):
    """Display full configuration details with scrolling"""
    curses.curs_set(0)
    scroll_offset = 0
    
    # Build all content lines
    content_lines = []
    content_lines.append(("Current Configuration", curses.A_BOLD))
    content_lines.append(("=" * 60, 0))
    content_lines.append(("", 0))
    
    # Basic info
    content_lines.append(("Node Information:", curses.A_BOLD))
    content_lines.append((f"  Hostname: {get_hostname()}", 0))
    content_lines.append((f"  IP Address: {get_ip()}", 0))
    mode = config.get('mode', 'N/A')
    mode_display = {'create': 'Create New Cluster', 'join': 'Join Existing Cluster', 'active': 'Active'}.get(mode, mode.title() if isinstance(mode, str) else 'N/A')
    content_lines.append((f"  Mode: {mode_display}", 0))
    content_lines.append((f"  Cluster Name: {config.get('cluster_name', 'N/A')}", 0))
    content_lines.append(("", 0))
    
    # Network configuration
    content_lines.append(("Network Configuration:", curses.A_BOLD))
    
    # Management network
    content_lines.append(("  Management Network:", curses.A_BOLD))
    mgmt_ifaces = config.get('mgmt_interfaces', [])
    mgmt_is_bond = config.get('mgmt_bond', False)
    if mgmt_is_bond:
        content_lines.append(("    Type: Bond (bond-mgmt)", 0))
        content_lines.append((f"    Slaves: {', '.join(mgmt_ifaces)}", 0))
    else:
        content_lines.append(("    Type: Standalone", 0))
        content_lines.append((f"    Interface: {mgmt_ifaces[0] if mgmt_ifaces else 'N/A'}", 0))
    content_lines.append(("    Bridge: mgmtbr0", 0))
    host_ip = config.get('host_ip', 'N/A')
    host_prefix = config.get('host_prefix', 'N/A')
    content_lines.append((f"    IP: {host_ip}/{host_prefix}", 0))
    content_lines.append((f"    Gateway: {config.get('host_gw', 'N/A')}", 0))
    content_lines.append(("", 0))
    
    # Management VM network
    content_lines.append(("  Management VM Network:", curses.A_BOLD))
    mgmt_ip = config.get('mgmt_ip', 'N/A')
    mgmt_prefix = config.get('host_prefix', 'N/A')
    mgmt_gw = config.get('host_gw', 'N/A')
    content_lines.append((f"    VM IP: {mgmt_ip}/{mgmt_prefix}", 0))
    content_lines.append((f"    Gateway: {mgmt_gw}", 0))
    content_lines.append(("", 0))
    
    # Storage network (if separate)
    if config.get('storage_separate'):
        content_lines.append(("  Storage Network:", curses.A_BOLD))
        storage_ifaces = config.get('storage_interfaces', [])
        storage_is_bond = config.get('storage_bond', False)
        if storage_is_bond:
            content_lines.append(("    Type: Bond (bond-storage)", 0))
            content_lines.append((f"    Slaves: {', '.join(storage_ifaces)}", 0))
        else:
            content_lines.append(("    Type: Standalone", 0))
            content_lines.append((f"    Interface: {storage_ifaces[0] if storage_ifaces else 'N/A'}", 0))
        content_lines.append(("    Bridge: storagebr0", 0))
        storage_ip = config.get('storage_ip', 'N/A')
        storage_prefix = config.get('storage_prefix', 'N/A')
        content_lines.append((f"    IP: {storage_ip}/{storage_prefix}", 0))
        content_lines.append((f"    Gateway: {config.get('storage_gw', 'N/A')}", 0))
        content_lines.append(("", 0))
    else:
        content_lines.append(("  Storage Network: Same as Management", 0))
        content_lines.append(("", 0))
    
    # DNS configuration
    content_lines.append(("  DNS Configuration:", curses.A_BOLD))
    content_lines.append((f"    Primary DNS: {config.get('primary_dns', 'N/A')}", 0))
    secondary_dns = config.get('secondary_dns', '')
    if secondary_dns:
        content_lines.append((f"    Secondary DNS: {secondary_dns}", 0))
    content_lines.append(("", 0))
    
    # Mode-specific configuration
    if config.get('mode') == 'create':
        content_lines.append(("Management Server Configuration:", curses.A_BOLD))
        
        # HA Mode information
        ha_mode = config.get('ha_mode', False)
        content_lines.append((f"  HA Mode: {'Enabled' if ha_mode else 'Disabled'}", 0))
        
        if ha_mode:
            content_lines.append(("  HA Management IPs:", 0))
            for idx, ip in enumerate(config.get('ha_mgmt_ips', []), 1):
                content_lines.append((f"    Server {idx}: {ip}", 0))
            
            content_lines.append(("  HA Storage IPs:", 0))
            for idx, ip in enumerate(config.get('ha_storage_ips', []), 1):
                content_lines.append((f"    Server {idx}: {ip}", 0))
            
            content_lines.append(("  HA MySQL IPs:", 0))
            for idx, ip in enumerate(config.get('ha_mysql_ips', []), 1):
                content_lines.append((f"    MySQL {idx}: {ip}", 0))
            
            content_lines.append((f"  Virtual IP: {config.get('ha_vip', 'N/A')}", 0))
        
        # Database configuration
        content_lines.append(("", 0))
        content_lines.append(("Database Configuration:", curses.A_BOLD))
        db_mode = config.get('db_mode', 'auto')
        if db_mode == 'auto':
            content_lines.append(("  Mode: Automatic MySQL VM", 0))
            if ha_mode:
                content_lines.append(("  MySQL IPs: (see HA MySQL IPs above)", 0))
            else:
                mysql_ip = config.get('mysql_ip', config.get('db_host', 'N/A'))
                content_lines.append((f"  MySQL IP: {mysql_ip}", 0))
        else:
            content_lines.append(("  Mode: External Database", 0))
            content_lines.append((f"  Database Host: {config.get('db_host', 'N/A')}", 0))
        
        content_lines.append(("", 0))
        
        # Ceph Storage Configuration
        if config.get('storage_backend') == 'ceph':
            content_lines.append(("Storage Backend: Ceph", curses.A_BOLD))
            content_lines.append((f"  Ceph Network: {config.get('ceph_public_network', 'N/A')}", 0))
            osd_disks = config.get('ceph_osd_disks', [])
            if osd_disks:
                content_lines.append((f"  OSD Disks: {', '.join(osd_disks)}", 0))
            else:
                content_lines.append(("  OSD Disks: None configured", 0))
    else:
        content_lines.append(("Join Configuration:", curses.A_BOLD))
        content_lines.append((f"  Management Server: {config.get('mgmt_server', 'N/A')}", 0))
        content_lines.append((f"  Hypervisor Type: {config.get('hypervisor', 'N/A').upper()}", 0))
    
    content_lines.append(("", 0))
    content_lines.append(("=" * 60, 0))
    
    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        
        # Calculate visible area
        visible_lines = h - 4  # Leave space for header and footer
        max_scroll = max(0, len(content_lines) - visible_lines)
        
        # Clamp scroll offset
        scroll_offset = max(0, min(scroll_offset, max_scroll))
        
        # Display visible content
        for idx in range(visible_lines):
            line_idx = scroll_offset + idx
            if line_idx < len(content_lines):
                text, attr = content_lines[line_idx]
                safe_addstr(stdscr, 2 + idx, 2, text, attr)
        
        # Footer with instructions
        footer_y = h - 2
        if max_scroll > 0:
            safe_addstr(stdscr, footer_y, 2, 
                       f"↑↓ to scroll ({scroll_offset + 1}/{len(content_lines)}) | Q to return")
        else:
            safe_addstr(stdscr, footer_y, 2, "Press Q to return to dashboard...")
        
        stdscr.refresh()
        
        key = stdscr.getch()
        
        if key == curses.KEY_UP:
            scroll_offset -= 1
        elif key == curses.KEY_DOWN:
            scroll_offset += 1
        elif key == curses.KEY_PPAGE:  # Page Up
            scroll_offset -= visible_lines
        elif key == curses.KEY_NPAGE:  # Page Down
            scroll_offset += visible_lines
        elif key in [ord('q'), ord('Q')]:
            break


def view_system_status(stdscr, config: Dict):
    """Display system status with scrolling"""
    curses.curs_set(0)
    scroll_offset = 0
    
    while True:
        # Build content dynamically (refresh each loop for live data)
        content_lines = []
        content_lines.append(("System Status", curses.A_BOLD))
        content_lines.append(("=" * 60, 0))
        content_lines.append(("", 0))
        
        # System Resources
        content_lines.append(("System Resources:", curses.A_BOLD))
        cpu_percent = psutil.cpu_percent(interval=0.1)
        content_lines.append((f"  CPU Usage: {cpu_percent}%", 0))
        
        mem = psutil.virtual_memory()
        content_lines.append((f"  Memory: {mem.percent}% ({mem.used // (1024**3)}GB / {mem.total // (1024**3)}GB)", 0))
        
        disk = psutil.disk_usage('/')
        content_lines.append((f"  Disk: {disk.percent}% ({disk.used // (1024**3)}GB / {disk.total // (1024**3)}GB)", 0))
        content_lines.append(("", 0))
        
        # System Information
        content_lines.append(("System Information:", curses.A_BOLD))
        import platform
        content_lines.append((f"  OS: {platform.system()} {platform.release()}", 0))
        content_lines.append((f"  Kernel: {platform.version()}", 0))
        
        uptime_seconds = time.time() - psutil.boot_time()
        uptime_hours = int(uptime_seconds // 3600)
        uptime_minutes = int((uptime_seconds % 3600) // 60)
        content_lines.append((f"  Uptime: {uptime_hours}h {uptime_minutes}m", 0))
        content_lines.append(("", 0))
        
        # HA Configuration (if enabled)
        if config.get('mode') == 'create' and config.get('ha_mode'):
            content_lines.append(("High Availability Configuration:", curses.A_BOLD))
            content_lines.append(("  Mode: Enabled (3-node cluster)", 0))
            content_lines.append((f"  Virtual IP: {config.get('ha_vip', 'N/A')}", 0))
            content_lines.append(("", 0))
            
            content_lines.append(("  Management Server IPs:", curses.A_BOLD))
            for idx, ip in enumerate(config.get('ha_mgmt_ips', []), 1):
                content_lines.append((f"    Server {idx}: {ip}", 0))
            content_lines.append(("", 0))
            
            content_lines.append(("  Storage Network IPs:", curses.A_BOLD))
            for idx, ip in enumerate(config.get('ha_storage_ips', []), 1):
                content_lines.append((f"    Server {idx}: {ip}", 0))
            content_lines.append(("", 0))
            
            content_lines.append(("  MySQL Server IPs:", curses.A_BOLD))
            for idx, ip in enumerate(config.get('ha_mysql_ips', []), 1):
                content_lines.append((f"    MySQL {idx}: {ip}", 0))
            content_lines.append(("", 0))
            
            # HA Status checks (placeholder for now)
            content_lines.append(("  Cluster Status:", curses.A_BOLD))
            content_lines.append(("    Node 1: Unknown", 0))
            content_lines.append(("    Node 2: Unknown", 0))
            content_lines.append(("    Node 3: Unknown", 0))
            content_lines.append(("    VIP Status: Not configured", 0))
            content_lines.append(("", 0))
        
        # CloudStack Services (placeholder)
        content_lines.append(("CloudStack Services:", curses.A_BOLD))
        
        import subprocess
        import os
        
        if config.get('mode') == 'create':
            # Check cloudstack-management service
            try:
                result = subprocess.run(['systemctl', 'is-active', 'cloudstack-management'], 
                                      capture_output=True, text=True, timeout=2)
                status = result.stdout.strip()
                content_lines.append((f"  cloudstack-management: {status}", 0))
            except:
                # Check if installed
                if os.path.exists('/usr/share/cloudstack-management/'):
                    content_lines.append(("  cloudstack-management: Installed (status unknown)", 0))
                else:
                    content_lines.append(("  cloudstack-management: Not installed", 0))
            
            # Check MySQL service
            try:
                result = subprocess.run(['systemctl', 'is-active', 'mysql'], 
                                      capture_output=True, text=True, timeout=2)
                status = result.stdout.strip()
                content_lines.append((f"  MySQL: {status}", 0))
            except:
                try:
                    result = subprocess.run(['systemctl', 'is-active', 'mariadb'], 
                                          capture_output=True, text=True, timeout=2)
                    status = result.stdout.strip()
                    content_lines.append((f"  MariaDB: {status}", 0))
                except:
                    content_lines.append(("  MySQL/MariaDB: Not installed", 0))
            
            # Check Ceph service
            try:
                result = subprocess.run(['systemctl', 'is-active', 'ceph-mon@*'], 
                                      capture_output=True, text=True, timeout=2, shell=True)
                status = result.stdout.strip()
                if status:
                    content_lines.append((f"  Ceph Monitor: {status}", 0))
                else:
                    content_lines.append(("  Ceph Monitor: Not running", 0))
            except:
                content_lines.append(("  Ceph: Not installed", 0))
        else:
            # Check cloudstack-agent service
            try:
                result = subprocess.run(['systemctl', 'is-active', 'cloudstack-agent'], 
                                      capture_output=True, text=True, timeout=2)
                status = result.stdout.strip()
                content_lines.append((f"  cloudstack-agent: {status}", 0))
            except:
                if os.path.exists('/usr/share/cloudstack-agent/'):
                    content_lines.append(("  cloudstack-agent: Installed (status unknown)", 0))
                else:
                    content_lines.append(("  cloudstack-agent: Not installed", 0))
            
            # Check hypervisor service based on type
            hypervisor = config.get('hypervisor', 'kvm')
            if hypervisor == 'kvm':
                try:
                    result = subprocess.run(['systemctl', 'is-active', 'libvirtd'], 
                                          capture_output=True, text=True, timeout=2)
                    status = result.stdout.strip()
                    content_lines.append((f"  libvirtd: {status}", 0))
                except:
                    content_lines.append(("  libvirtd: Not installed", 0))
            elif hypervisor == 'xenserver':
                content_lines.append(("  XenServer: Check manually", 0))
            elif hypervisor == 'vmware':
                content_lines.append(("  VMware: Check manually", 0))
        
        content_lines.append(("", 0))
        content_lines.append(("=" * 60, 0))
        
        # Display
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        
        visible_lines = h - 4
        max_scroll = max(0, len(content_lines) - visible_lines)
        scroll_offset = max(0, min(scroll_offset, max_scroll))
        
        for idx in range(visible_lines):
            line_idx = scroll_offset + idx
            if line_idx < len(content_lines):
                text, attr = content_lines[line_idx]
                safe_addstr(stdscr, 2 + idx, 2, text, attr)
        
        footer_y = h - 2
        if max_scroll > 0:
            safe_addstr(stdscr, footer_y, 2, 
                       f"↑↓ to scroll | R to refresh | Q to return")
        else:
            safe_addstr(stdscr, footer_y, 2, "R to refresh | Q to return to dashboard...")
        
        stdscr.refresh()
        
        stdscr.timeout(100)  # Non-blocking getch with 100ms timeout
        key = stdscr.getch()
        stdscr.timeout(-1)  # Reset to blocking
        
        if key == curses.KEY_UP:
            scroll_offset -= 1
        elif key == curses.KEY_DOWN:
            scroll_offset += 1
        elif key == curses.KEY_PPAGE:
            scroll_offset -= visible_lines
        elif key == curses.KEY_NPAGE:
            scroll_offset += visible_lines
        elif key in [ord('r'), ord('R')]:
            scroll_offset = 0  # Reset scroll on refresh
        elif key in [ord('q'), ord('Q')]:
            break


def view_network_info(stdscr, config: Dict):
    """Display network information with scrolling"""
    curses.curs_set(0)
    scroll_offset = 0
    
    while True:
        # Build content dynamically (refresh each loop for live data)
        content_lines = []
        content_lines.append(("Network Information", curses.A_BOLD))
        content_lines.append(("=" * 60, 0))
        content_lines.append(("", 0))
        
        # Configuration
        content_lines.append(("Network Configuration:", curses.A_BOLD))
        
        # Management network
        content_lines.append(("  Management Network:", curses.A_BOLD))
        mgmt_ifaces = config.get('mgmt_interfaces', [])
        mgmt_is_bond = config.get('mgmt_bond', False)
        if mgmt_is_bond:
            content_lines.append(("    Type: Bond (bond-mgmt)", 0))
            content_lines.append((f"    Slaves: {', '.join(mgmt_ifaces)}", 0))
        else:
            content_lines.append(("    Type: Standalone", 0))
            content_lines.append((f"    Interface: {mgmt_ifaces[0] if mgmt_ifaces else 'N/A'}", 0))
        content_lines.append(("    Bridge: mgmtbr0", 0))
        host_ip = config.get('host_ip', 'N/A')
        host_prefix = config.get('host_prefix', 'N/A')
        content_lines.append((f"    IP: {host_ip}/{host_prefix}", 0))
        content_lines.append((f"    Gateway: {config.get('host_gw', 'N/A')}", 0))
        content_lines.append(("", 0))
        
        # Storage network (if separate)
        if config.get('storage_separate'):
            content_lines.append(("  Storage Network:", curses.A_BOLD))
            storage_ifaces = config.get('storage_interfaces', [])
            storage_is_bond = config.get('storage_bond', False)
            if storage_is_bond:
                content_lines.append(("    Type: Bond (bond-storage)", 0))
                content_lines.append((f"    Slaves: {', '.join(storage_ifaces)}", 0))
            else:
                content_lines.append(("    Type: Standalone", 0))
                content_lines.append((f"    Interface: {storage_ifaces[0] if storage_ifaces else 'N/A'}", 0))
            content_lines.append(("    Bridge: storagebr0", 0))
            storage_ip = config.get('storage_ip', 'N/A')
            storage_prefix = config.get('storage_prefix', 'N/A')
            content_lines.append((f"    IP: {storage_ip}/{storage_prefix}", 0))
            content_lines.append((f"    Gateway: {config.get('storage_gw', 'N/A')}", 0))
            content_lines.append(("", 0))
        
        # Management VM network
        content_lines.append(("  Management VM Network:", curses.A_BOLD))
        mgmt_ip = config.get('mgmt_ip', 'N/A')
        # Management VM uses same network as host
        mgmt_prefix = config.get('host_prefix', 'N/A')
        mgmt_gw = config.get('host_gw', 'N/A')
        content_lines.append((f"    VM IP: {mgmt_ip}/{mgmt_prefix}", 0))
        content_lines.append((f"    Gateway: {mgmt_gw}", 0))
        content_lines.append(("", 0))
        
        # Network Interfaces Status
        content_lines.append(("Network Interfaces:", curses.A_BOLD))
        net_if_stats = psutil.net_if_stats()
        net_if_addrs = psutil.net_if_addrs()
        
        for iface in sorted(net_if_stats.keys()):
            if iface == 'lo':
                continue
            
            stats = net_if_stats[iface]
            status = "UP" if stats.isup else "DOWN"
            speed = f"{stats.speed}Mbps" if stats.speed > 0 else "N/A"
            
            content_lines.append((f"  {iface}:", curses.A_BOLD))
            content_lines.append((f"    Status: {status}", 0))
            content_lines.append((f"    Speed: {speed}", 0))
            
            # Get IP addresses
            if iface in net_if_addrs:
                for addr in net_if_addrs[iface]:
                    if addr.family == 2:  # AF_INET (IPv4)
                        content_lines.append((f"    IPv4: {addr.address}/{addr.netmask}", 0))
                    elif addr.family == 10:  # AF_INET6 (IPv6)
                        content_lines.append((f"    IPv6: {addr.address}", 0))
            
            content_lines.append(("", 0))
        
        # Network Traffic Statistics
        content_lines.append(("Network Traffic:", curses.A_BOLD))
        net_io = psutil.net_io_counters(pernic=True)
        
        for iface in sorted(net_io.keys()):
            if iface == 'lo':
                continue
            
            io = net_io[iface]
            rx_mb = io.bytes_recv / (1024**2)
            tx_mb = io.bytes_sent / (1024**2)
            rx_packets = io.packets_recv
            tx_packets = io.packets_sent
            rx_errors = io.errin
            tx_errors = io.errout
            
            content_lines.append((f"  {iface}:", curses.A_BOLD))
            content_lines.append((f"    RX: {rx_mb:.2f} MB ({rx_packets} packets, {rx_errors} errors)", 0))
            content_lines.append((f"    TX: {tx_mb:.2f} MB ({tx_packets} packets, {tx_errors} errors)", 0))
            content_lines.append(("", 0))
        
        # Connectivity Tests (placeholder)
        content_lines.append(("Connectivity:", curses.A_BOLD))
        content_lines.append((f"  Default Gateway: {config.get('mgmt_gw', 'N/A')}", 0))
        content_lines.append(("  DNS Resolution: Not tested", 0))
        content_lines.append(("  NTP Sync: Not tested", 0))
        
        content_lines.append(("", 0))
        content_lines.append(("=" * 60, 0))
        
        # Display
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        
        visible_lines = h - 4
        max_scroll = max(0, len(content_lines) - visible_lines)
        scroll_offset = max(0, min(scroll_offset, max_scroll))
        
        for idx in range(visible_lines):
            line_idx = scroll_offset + idx
            if line_idx < len(content_lines):
                text, attr = content_lines[line_idx]
                safe_addstr(stdscr, 2 + idx, 2, text, attr)
        
        footer_y = h - 2
        if max_scroll > 0:
            safe_addstr(stdscr, footer_y, 2, 
                       f"↑↓ to scroll | R to refresh | Q to return")
        else:
            safe_addstr(stdscr, footer_y, 2, "R to refresh | Q to return to dashboard...")
        
        stdscr.refresh()
        
        stdscr.timeout(100)  # Non-blocking getch with 100ms timeout
        key = stdscr.getch()
        stdscr.timeout(-1)  # Reset to blocking
        
        if key == curses.KEY_UP:
            scroll_offset -= 1
        elif key == curses.KEY_DOWN:
            scroll_offset += 1
        elif key == curses.KEY_PPAGE:
            scroll_offset -= visible_lines
        elif key == curses.KEY_NPAGE:
            scroll_offset += visible_lines
        elif key in [ord('r'), ord('R')]:
            scroll_offset = 0  # Reset scroll on refresh
        elif key in [ord('q'), ord('Q')]:
            break


def view_storage_info(stdscr, config: Dict):
    """Display storage information with scrolling"""
    curses.curs_set(0)
    scroll_offset = 0
    
    while True:
        # Build content dynamically (refresh each loop for live data)
        content_lines = []
        content_lines.append(("Storage Information", curses.A_BOLD))
        content_lines.append(("=" * 60, 0))
        content_lines.append(("", 0))
        
        # Disk Partitions
        content_lines.append(("Disk Partitions:", curses.A_BOLD))
        partitions = psutil.disk_partitions()
        
        for partition in partitions:
            content_lines.append((f"  {partition.device}:", curses.A_BOLD))
            content_lines.append((f"    Mount Point: {partition.mountpoint}", 0))
            content_lines.append((f"    Filesystem: {partition.fstype}", 0))
            
            try:
                usage = psutil.disk_usage(partition.mountpoint)
                total_gb = usage.total / (1024**3)
                used_gb = usage.used / (1024**3)
                free_gb = usage.free / (1024**3)
                
                content_lines.append((f"    Total: {total_gb:.2f} GB", 0))
                content_lines.append((f"    Used: {used_gb:.2f} GB ({usage.percent}%)", 0))
                content_lines.append((f"    Free: {free_gb:.2f} GB", 0))
            except PermissionError:
                content_lines.append(("    Usage: Permission denied", 0))
            
            content_lines.append(("", 0))
        
        # Disk I/O Statistics
        content_lines.append(("Disk I/O Statistics:", curses.A_BOLD))
        try:
            disk_io = psutil.disk_io_counters(perdisk=True)
            
            for disk_name in sorted(disk_io.keys()):
                io = disk_io[disk_name]
                read_mb = io.read_bytes / (1024**2)
                write_mb = io.write_bytes / (1024**2)
                
                content_lines.append((f"  {disk_name}:", curses.A_BOLD))
                content_lines.append((f"    Read: {read_mb:.2f} MB ({io.read_count} operations)", 0))
                content_lines.append((f"    Write: {write_mb:.2f} MB ({io.write_count} operations)", 0))
                content_lines.append((f"    Read Time: {io.read_time} ms", 0))
                content_lines.append((f"    Write Time: {io.write_time} ms", 0))
                content_lines.append(("", 0))
        except Exception as e:
            content_lines.append((f"  Error reading disk I/O: {str(e)}", 0))
            content_lines.append(("", 0))
        
        # Storage Configuration (if available)
        content_lines.append(("Storage Configuration:", curses.A_BOLD))
        if config.get('mode') == 'create':
            # Ceph Storage
            if config.get('storage_backend') == 'ceph':
                content_lines.append(("  Storage Backend: Ceph", 0))
                content_lines.append((f"  Ceph Network: {config.get('ceph_public_network', 'N/A')}", 0))
                
                osd_disks = config.get('ceph_osd_disks', [])
                if osd_disks:
                    content_lines.append((f"  OSD Disks: {', '.join(osd_disks)}", 0))
                else:
                    content_lines.append(("  OSD Disks: None configured", 0))
                
                # Check Ceph status
                try:
                    import subprocess
                    result = subprocess.run(['ceph', 'status'], 
                                          capture_output=True, text=True, timeout=5)
                    if result.returncode == 0:
                        content_lines.append(("  Ceph Status: Running", 0))
                    else:
                        content_lines.append(("  Ceph Status: Not running", 0))
                except:
                    content_lines.append(("  Ceph Status: Not installed", 0))
            else:
                content_lines.append(("  Storage Backend: Not configured", 0))
            
            # Check for secondary storage mount
            secondary_mounted = False
            for partition in partitions:
                if 'secondary' in partition.mountpoint.lower():
                    secondary_mounted = True
                    content_lines.append((f"  Secondary Storage: Mounted at {partition.mountpoint}", 0))
                    break
            if not secondary_mounted:
                content_lines.append(("  Secondary Storage: Not mounted", 0))
            
            # Check for primary storage configuration
            primary_configured = False
            for partition in partitions:
                if 'primary' in partition.mountpoint.lower() or partition.mountpoint.startswith('/mnt/'):
                    if 'secondary' not in partition.mountpoint.lower():
                        primary_configured = True
                        content_lines.append((f"  Primary Storage: Found at {partition.mountpoint}", 0))
                        break
            if not primary_configured:
                content_lines.append(("  Primary Storage: Not configured", 0))
        else:
            # Hypervisor storage
            content_lines.append(("  Local Storage: Available", 0))
            
            # Check for libvirt images directory (KVM)
            import os
            libvirt_path = "/var/lib/libvirt/images"
            if os.path.exists(libvirt_path):
                try:
                    usage = psutil.disk_usage(libvirt_path)
                    free_gb = usage.free / (1024**3)
                    content_lines.append((f"  VM Storage Path: {libvirt_path} ({free_gb:.2f} GB free)", 0))
                except:
                    content_lines.append((f"  VM Storage Path: {libvirt_path}", 0))
            else:
                content_lines.append(("  VM Storage Path: Not found", 0))
            
            # Check for shared storage mounts
            shared_found = False
            for partition in partitions:
                if partition.fstype in ['nfs', 'nfs4', 'cifs']:
                    shared_found = True
                    content_lines.append((f"  Shared Storage: {partition.device} at {partition.mountpoint}", 0))
            if not shared_found:
                content_lines.append(("  Shared Storage: Not configured", 0))
        
        content_lines.append(("", 0))
        
        # Mount Points Summary
        content_lines.append(("Mount Points Summary:", curses.A_BOLD))
        total_mounts = len(partitions)
        content_lines.append((f"  Total Mount Points: {total_mounts}", 0))
        
        # Calculate total storage
        total_storage = 0
        used_storage = 0
        for partition in partitions:
            try:
                usage = psutil.disk_usage(partition.mountpoint)
                total_storage += usage.total
                used_storage += usage.used
            except:
                pass
        
        if total_storage > 0:
            total_storage_gb = total_storage / (1024**3)
            used_storage_gb = used_storage / (1024**3)
            free_storage_gb = (total_storage - used_storage) / (1024**3)
            usage_percent = (used_storage / total_storage) * 100
            
            content_lines.append((f"  Total Storage: {total_storage_gb:.2f} GB", 0))
            content_lines.append((f"  Used Storage: {used_storage_gb:.2f} GB ({usage_percent:.1f}%)", 0))
            content_lines.append((f"  Free Storage: {free_storage_gb:.2f} GB", 0))
        
        content_lines.append(("", 0))
        content_lines.append(("=" * 60, 0))
        
        # Display
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        
        visible_lines = h - 4
        max_scroll = max(0, len(content_lines) - visible_lines)
        scroll_offset = max(0, min(scroll_offset, max_scroll))
        
        for idx in range(visible_lines):
            line_idx = scroll_offset + idx
            if line_idx < len(content_lines):
                text, attr = content_lines[line_idx]
                safe_addstr(stdscr, 2 + idx, 2, text, attr)
        
        footer_y = h - 2
        if max_scroll > 0:
            safe_addstr(stdscr, footer_y, 2, 
                       f"↑↓ to scroll | R to refresh | Q to return")
        else:
            safe_addstr(stdscr, footer_y, 2, "R to refresh | Q to return to dashboard...")
        
        stdscr.refresh()
        
        stdscr.timeout(100)  # Non-blocking getch with 100ms timeout
        key = stdscr.getch()
        stdscr.timeout(-1)  # Reset to blocking
        
        if key == curses.KEY_UP:
            scroll_offset -= 1
        elif key == curses.KEY_DOWN:
            scroll_offset += 1
        elif key == curses.KEY_PPAGE:
            scroll_offset -= visible_lines
        elif key == curses.KEY_NPAGE:
            scroll_offset += visible_lines
        elif key in [ord('r'), ord('R')]:
            scroll_offset = 0  # Reset scroll on refresh
        elif key in [ord('q'), ord('Q')]:
            break


def apply_config(stdscr, config: Dict):
    """Apply configuration and install CloudStack"""
    show_message(stdscr, "Installing", "Applying configuration...", wait=False)
    time.sleep(1)
    
    # Save configuration
    if not save_config(config):
        show_message(stdscr, "Error", "Failed to save configuration!")
        return
    
    show_message(stdscr, "Success", "Configuration applied successfully!", wait=False)
    time.sleep(2)
