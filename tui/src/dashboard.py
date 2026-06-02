"""
Main dashboard interface
"""

import curses
import os
from typing import Dict

import psutil

from src.config import load_config, save_config
from src.ha_collector import collect_ha_config, merge_ha_config, should_show_enable_ha
from src.ui_components import safe_addstr, input_field
from src.utils import get_hostname, get_ip
from src.views import view_configuration, view_system_status, view_network_info, view_storage_info, apply_config, show_message
from src.wizard import setup_wizard
from src.log_viewer import view_logs


def verify_password(stdscr, password: str) -> bool:
    """Verify password against root user's password.

    Uses the system's /usr/bin/su to validate — this works regardless
    of Python version (no deprecated crypt module) and doesn't require
    direct read access to /etc/shadow.
    """
    import subprocess
    try:
        result = subprocess.run(
            ['su', '-c', 'true', 'root'],
            input=password + '\n',
            capture_output=True,
            text=True,
            timeout=10,
        )
        return result.returncode == 0
    except Exception:
        return False


def prompt_password(stdscr) -> bool:
    """Prompt for password and verify"""
    h, w = stdscr.getmaxyx()
    
    # Create password prompt window
    prompt_h = 10
    prompt_w = 60
    start_y = (h - prompt_h) // 2
    start_x = (w - prompt_w) // 2
    
    win = curses.newwin(prompt_h, prompt_w, start_y, start_x)
    win.box()
    win.timeout(-1)  # Ensure blocking mode for password input
    
    safe_addstr(win, 1, 2, "Password Required", curses.A_BOLD)
    safe_addstr(win, 3, 2, "Enter root password to reconfigure:")
    safe_addstr(win, 5, 2, "Password: ")
    safe_addstr(win, 7, 2, "Press ESC to cancel")
    
    win.refresh()
    
    # Get password input (masked)
    curses.echo()
    curses.curs_set(1)
    
    password = ""
    y, x = 5, 12
    
    while True:
        win.move(y, x + len(password))
        ch = win.getch()
        
        if ch == 27:  # ESC
            curses.noecho()
            curses.curs_set(0)
            return False
        elif ch in (curses.KEY_ENTER, 10, 13):  # Enter
            break
        elif ch in (curses.KEY_BACKSPACE, 127, 8):  # Backspace
            if password:
                password = password[:-1]
                win.addstr(y, x, " " * 40)  # Clear line
                win.addstr(y, x, "*" * len(password))
        elif 32 <= ch <= 126:  # Printable characters
            password += chr(ch)
            win.addstr(y, x + len(password) - 1, "*")
    
    curses.noecho()
    curses.curs_set(0)
    
    # Verify password
    if verify_password(stdscr, password):
        return True
    else:
        show_message(stdscr, "Access Denied", "Invalid password", wait=True)
        return False


def dashboard(stdscr, config: Dict):
    """Main dashboard interface"""
    curses.curs_set(0)
    curses.start_color()
    curses.init_pair(1, curses.COLOR_BLACK, curses.COLOR_CYAN)
    
    # Initialize CPU monitoring to establish baseline
    psutil.cpu_percent(interval=None)
    
    # Set timeout for getch() to refresh every 1 second
    stdscr.timeout(1000)
    
    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        
        # Reload config from disk to pick up mode transitions (e.g. create → active)
        refreshed = load_config()
        if refreshed:
            config = refreshed
        
        # Calculate panel width
        left_width = int(w * 0.35)
        
        # Left panel - Menu
        for i in range(h):
            try:
                safe_addstr(stdscr, i, 0, " " * left_width, curses.color_pair(1))
            except curses.error:
                pass
        
        safe_addstr(stdscr, 1, 2, "CloudStack Console", curses.A_BOLD | curses.color_pair(1))
        safe_addstr(stdscr, 3, 2, "1. View Configuration", curses.color_pair(1))
        safe_addstr(stdscr, 4, 2, "2. System Status", curses.color_pair(1))
        safe_addstr(stdscr, 5, 2, "3. Network Info", curses.color_pair(1))
        safe_addstr(stdscr, 6, 2, "4. Storage Info", curses.color_pair(1))
        safe_addstr(stdscr, 7, 2, "5. View Logs", curses.color_pair(1))
        safe_addstr(stdscr, 8, 2, "6. Shell Access (Root Password Required)", curses.color_pair(1))
        safe_addstr(stdscr, 9, 2, "7. Reconfigure (Root Password Required)", curses.color_pair(1))
        if should_show_enable_ha(config):
            safe_addstr(stdscr, 10, 2, "8. Enable HA (Root Password Required)", curses.color_pair(1))
        
        # Right panel - Information
        safe_addstr(stdscr, 2, left_width + 4, "Node Information", curses.A_BOLD)
        safe_addstr(stdscr, 4, left_width + 4, f"Hostname: {get_hostname()}")
        safe_addstr(stdscr, 5, left_width + 4, f"IP Address: {get_ip()}")
        safe_addstr(stdscr, 6, left_width + 4, f"Mode: {config.get('mode', 'N/A').title()}")
        safe_addstr(stdscr, 7, left_width + 4, f"Cluster: {config.get('cluster_name', 'N/A')}")
        
        row = 9
        
        # Show HA Mode if create mode (management node)
        if config.get('mode') == 'create' and config.get('ha_mode'):
            safe_addstr(stdscr, row, left_width + 4, "HA Cluster", curses.A_BOLD)
            row += 1
            safe_addstr(stdscr, row, left_width + 4, f"VIP: {config.get('ha_vip', 'N/A')}")
            row += 1
            safe_addstr(stdscr, row, left_width + 4, "Nodes: 3 (Press 2 for status)")
            row += 2
        else:
            row += 1
        
        safe_addstr(stdscr, row, left_width + 4, "System Resources", curses.A_BOLD)
        row += 2
        safe_addstr(stdscr, row, left_width + 4, f"CPU Usage: {psutil.cpu_percent()}%")
        row += 1
        safe_addstr(stdscr, row, left_width + 4, f"Memory: {psutil.virtual_memory().percent}%")
        row += 1
        safe_addstr(stdscr, row, left_width + 4, f"Disk: {psutil.disk_usage('/').percent}%")
        row += 2
        
        safe_addstr(stdscr, row, left_width + 4, "Network Configuration", curses.A_BOLD)
        row += 2
        
        mgmt_ifaces = ', '.join(config.get('mgmt_interfaces', []))
        mgmt_type = "Bond" if config.get('mgmt_bond') else "Single"
        safe_addstr(stdscr, row, left_width + 4, f"Management: {mgmt_type} ({mgmt_ifaces})")
        row += 1
        safe_addstr(stdscr, row, left_width + 4, f"IP: {config.get('mgmt_ip', 'N/A')}/{config.get('mgmt_netmask', 'N/A')}")
        row += 1
        safe_addstr(stdscr, row, left_width + 4, f"Gateway: {config.get('mgmt_gw', 'N/A')}")
        
        stdscr.refresh()
        
        # Handle input
        key = stdscr.getch()
        
        if key == ord('1'):
            # View Configuration
            view_configuration(stdscr, config)
        elif key == ord('2'):
            # System Status
            view_system_status(stdscr, config)
        elif key == ord('3'):
            # Network Info
            view_network_info(stdscr, config)
        elif key == ord('4'):
            # Storage Info
            view_storage_info(stdscr, config)
        elif key == ord('5'):
            # View Logs
            view_logs(stdscr, config)
        elif key == ord('6'):
            # Shell Access - require password
            if prompt_password(stdscr):
                # Exit curses temporarily
                curses.endwin()
                
                # Reset terminal to normal state
                import subprocess
                import tempfile
                import os
                
                # Reset terminal completely
                subprocess.call(['reset'])
                
                # Clear screen
                subprocess.call(['clear'])
                
                # Show colorful banner with ANSI colors
                print("\033[1;36m" + "=" * 70 + "\033[0m")
                print("\033[1;32m" + "  CloudStack Shell Access" + "\033[0m")
                print("\033[1;36m" + "=" * 70 + "\033[0m")
                print("\033[1;33m  You are now in a root shell.\033[0m")
                print("\033[1;33m  Type 'exit' to return to the CloudStack console.\033[0m")
                print("\033[1;36m" + "=" * 70 + "\033[0m")
                print()
                print("\033[1;37mUseful Commands:\033[0m")
                print("  \033[0;36mip addr\033[0m          - Show network interfaces")
                print("  \033[0;36msystemctl status\033[0m - Check service status")
                print("  \033[0;36mtail -f /var/log/\033[0m - View logs")
                print("  \033[0;36mvirsh list\033[0m       - List virtual machines")
                print("  \033[0;36mceph status\033[0m      - Check Ceph cluster")
                print("  \033[0;36mll\033[0m               - List files (alias)")
                print("\033[1;36m" + "=" * 70 + "\033[0m")
                print()
                print("\033[1;33m  Note: Ctrl+C will terminate running commands (not exit shell)\033[0m")
                print()
                
                # Create custom bashrc for this session
                # Use raw string to avoid escaping issues
                bashrc_content = r"""# CloudStack Shell Session

# Source system bashrc for basic functionality
if [ -f /etc/bashrc ]; then
    source /etc/bashrc
elif [ -f /etc/bash.bashrc ]; then
    source /etc/bash.bashrc
fi

# Source profile for PATH and other settings
if [ -f /etc/profile ]; then
    source /etc/profile
fi

# Enable command line editing
set -o emacs

# Set prompt command to ensure PS1 is always set
PROMPT_COMMAND='export PS1="\[\e[1;32m\][CloudStack Shell]\[\e[0m\] \[\e[1;34m\]\w\[\e[0m\] \$ "'

# Also set PS1 directly
export PS1='\[\e[1;32m\][CloudStack Shell]\[\e[0m\] \[\e[1;34m\]\w\[\e[0m\] \$ '

# Helpful aliases
alias ll='ls -lah'
alias logs='journalctl -f'
alias cloudstack-logs='tail -f /var/log/vcontroller.log'
alias network='ip addr show'

# Show welcome message
echo ""
echo -e "\e[1;32mShell ready!\e[0m Ctrl+C terminates commands, type 'exit' to return to console"
echo ""
"""
                
                # Write custom bashrc to temp file
                with tempfile.NamedTemporaryFile(mode='w', suffix='.bashrc', delete=False) as f:
                    bashrc_path = f.name
                    f.write(bashrc_content)
                
                # Drop to shell with custom bashrc
                try:
                    subprocess.call(['/bin/bash', '--rcfile', bashrc_path, '-i'])
                finally:
                    # Clean up temp file
                    try:
                        os.unlink(bashrc_path)
                    except:
                        pass
                
                # Clear screen before returning
                subprocess.call(['clear'])
                
                # Reinitialize curses
                stdscr = curses.initscr()
                curses.noecho()
                curses.cbreak()
                stdscr.keypad(True)
                curses.curs_set(0)
                curses.start_color()
                curses.init_pair(1, curses.COLOR_BLACK, curses.COLOR_CYAN)
                
                # Show message that we're back
                show_message(stdscr, "Shell Exited", "Returning to CloudStack console...", wait=True)
        elif key == ord('7'):
            # Reconfigure - require password
            if prompt_password(stdscr):
                new_config = setup_wizard(stdscr)
                
                # Only apply if wizard completed successfully
                if new_config and len(new_config) > 0:
                    apply_config(stdscr, new_config)
                    config = new_config
            # If password fails or cancelled, just continue to dashboard
        elif key == ord('8'):
            # Enable HA - only in standalone create mode
            if should_show_enable_ha(config):
                if prompt_password(stdscr):
                    ha_config = collect_ha_config(stdscr, config)
                    if ha_config:
                        merged = merge_ha_config(config, ha_config)
                        if save_config(merged):
                            # Config saved — VController will detect the
                            # ha_mode change via the file watcher and run
                            # provision_ha_upgrade automatically.
                            config = merged
                            show_message(
                                stdscr, "HA Enabled",
                                "HA configuration saved. VController is provisioning HA VMs.\n"
                                "Check 'View Logs' (option 5) for progress.",
                                wait=True,
                            )
                        else:
                            show_message(stdscr, "Error", "Failed to save HA configuration", wait=True)
