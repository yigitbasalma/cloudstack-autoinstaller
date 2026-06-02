"""
Log viewer with sensitive data masking
"""

import curses
import re
import subprocess
from typing import List, Tuple
from pathlib import Path


# Patterns for sensitive data masking
SENSITIVE_PATTERNS = [
    # IP addresses (mask last octet)
    (r'\b(\d{1,3}\.\d{1,3}\.\d{1,3}\.)\d{1,3}\b', r'\1***'),
    
    # Passwords in various formats
    (r'(password["\']?\s*[:=]\s*["\']?)([^"\'\s]+)(["\']?)', r'\1********\3', re.IGNORECASE),
    (r'(passwd["\']?\s*[:=]\s*["\']?)([^"\'\s]+)(["\']?)', r'\1********\3', re.IGNORECASE),
    (r'(pwd["\']?\s*[:=]\s*["\']?)([^"\'\s]+)(["\']?)', r'\1********\3', re.IGNORECASE),
    
    # Database connection strings
    (r'(mysql://[^:]+:)([^@]+)(@)', r'\1********\3'),
    (r'(postgresql://[^:]+:)([^@]+)(@)', r'\1********\3'),
    
    # API keys and tokens
    (r'(api[_-]?key["\']?\s*[:=]\s*["\']?)([^"\'\s]+)(["\']?)', r'\1********\3', re.IGNORECASE),
    (r'(token["\']?\s*[:=]\s*["\']?)([^"\'\s]+)(["\']?)', r'\1********\3', re.IGNORECASE),
    (r'(secret["\']?\s*[:=]\s*["\']?)([^"\'\s]+)(["\']?)', r'\1********\3', re.IGNORECASE),
    
    # SSH keys (mask the key content)
    (r'(-----BEGIN [A-Z ]+ KEY-----)(.+?)(-----END [A-Z ]+ KEY-----)', r'\1\n[KEY CONTENT MASKED]\n\3', re.DOTALL),
    
    # UUIDs (mask middle part)
    (r'\b([0-9a-f]{8}-)([0-9a-f]{4}-[0-9a-f]{4}-)([0-9a-f]{4}-)([0-9a-f]{12})\b', r'\1****-****-\3****', re.IGNORECASE),
    
    # MAC addresses (mask last 3 octets)
    (r'\b([0-9a-f]{2}:[0-9a-f]{2}:)([0-9a-f]{2}:[0-9a-f]{2}:[0-9a-f]{2}:[0-9a-f]{2})\b', r'\1**:**:**:**', re.IGNORECASE),
    
    # Email addresses (mask username part)
    (r'\b([a-zA-Z0-9._%+-]{1,3})[a-zA-Z0-9._%+-]*@([a-zA-Z0-9.-]+\.[a-zA-Z]{2,})\b', r'\1***@\2'),
]


def mask_sensitive_data(text: str) -> str:
    """Mask sensitive data in log text"""
    masked_text = text
    
    for pattern_tuple in SENSITIVE_PATTERNS:
        if len(pattern_tuple) == 2:
            pattern, replacement = pattern_tuple
            flags = 0
        else:
            pattern, replacement, flags = pattern_tuple
        
        try:
            masked_text = re.sub(pattern, replacement, masked_text, flags=flags)
        except Exception:
            # If regex fails, continue with other patterns
            continue
    
    return masked_text


def get_log_files() -> List[Tuple[str, str]]:
    """Get list of available log files"""
    log_files = []
    
    # System logs
    system_logs = [
        ("/var/log/vcontroller.log", "VController Log"),
        ("/var/log/cloudstack-installer.log", "CloudStack Installer Log"),
        ("/var/log/syslog", "System Log"),
        ("/var/log/messages", "System Messages"),
        ("/var/log/kern.log", "Kernel Log"),
    ]
    
    for log_path, log_name in system_logs:
        if Path(log_path).exists():
            log_files.append((log_path, log_name))
    
    # Journalctl logs (special handling)
    log_files.append(("journalctl", "System Journal (journalctl)"))
    
    return log_files


def read_log_file(log_path: str, lines: int = 100, mask: bool = True) -> List[str]:
    """Read last N lines from log file"""
    try:
        if log_path == "journalctl":
            # Use journalctl for systemd logs
            result = subprocess.run(
                ['journalctl', '-n', str(lines), '--no-pager'],
                capture_output=True,
                text=True,
                timeout=5
            )
            log_lines = result.stdout.splitlines()
        else:
            # Read regular file
            result = subprocess.run(
                ['tail', '-n', str(lines), log_path],
                capture_output=True,
                text=True,
                timeout=5
            )
            log_lines = result.stdout.splitlines()
        
        # Mask sensitive data if requested
        if mask:
            log_lines = [mask_sensitive_data(line) for line in log_lines]
        
        return log_lines
    except subprocess.TimeoutExpired:
        return ["Error: Timeout reading log file"]
    except Exception as e:
        return [f"Error reading log: {str(e)}"]


def view_logs(stdscr, config: dict):
    """View logs with sensitive data masking"""
    from src.ui_components import safe_addstr
    
    curses.curs_set(0)
    
    # Get available log files
    log_files = get_log_files()
    
    if not log_files:
        from src.ui_components import show_message
        show_message(stdscr, "No Logs", "No log files found", wait=True)
        return
    
    selected_log = 0
    scroll_offset = 0
    log_lines = []
    mask_enabled = True
    auto_refresh = False
    
    # Load initial log
    log_path, log_name = log_files[selected_log]
    log_lines = read_log_file(log_path, lines=500, mask=mask_enabled)
    
    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        
        # Header
        safe_addstr(stdscr, 0, 2, "Log Viewer", curses.A_BOLD)
        safe_addstr(stdscr, 0, w - 30, f"Masking: {'ON' if mask_enabled else 'OFF'}", 
                   curses.A_BOLD if mask_enabled else 0)
        safe_addstr(stdscr, 0, w - 15, f"Auto: {'ON' if auto_refresh else 'OFF'}", 
                   curses.A_BOLD if auto_refresh else 0)
        
        # Log file selector
        safe_addstr(stdscr, 2, 2, "Select Log:", curses.A_BOLD)
        for idx, (path, name) in enumerate(log_files):
            attr = curses.A_REVERSE if idx == selected_log else 0
            safe_addstr(stdscr, 3 + idx, 4, f"{idx + 1}. {name}", attr)
        
        # Separator
        separator_y = 3 + len(log_files) + 1
        safe_addstr(stdscr, separator_y, 0, "=" * w)
        
        # Log content area
        content_start_y = separator_y + 1
        visible_lines = h - content_start_y - 3  # Leave space for footer
        
        max_scroll = max(0, len(log_lines) - visible_lines)
        scroll_offset = max(0, min(scroll_offset, max_scroll))
        
        # Display log lines
        for idx in range(visible_lines):
            line_idx = scroll_offset + idx
            if line_idx < len(log_lines):
                line = log_lines[line_idx]
                # Truncate line if too long
                if len(line) > w - 4:
                    line = line[:w - 7] + "..."
                
                # Color code based on log level
                attr = 0
                if 'ERROR' in line or 'FAILED' in line:
                    attr = curses.A_BOLD
                elif 'WARNING' in line or 'WARN' in line:
                    attr = curses.A_DIM
                
                safe_addstr(stdscr, content_start_y + idx, 2, line, attr)
        
        # Footer with instructions
        footer_y = h - 2
        safe_addstr(stdscr, footer_y, 2, 
                   "1-9: Select | ↑↓: Scroll | M: Toggle Mask | A: Auto-refresh | R: Refresh | Q: Quit")
        
        # Status line
        status_y = h - 1
        if log_lines:
            safe_addstr(stdscr, status_y, 2, 
                       f"Showing {scroll_offset + 1}-{min(scroll_offset + visible_lines, len(log_lines))} of {len(log_lines)} lines")
        
        stdscr.refresh()
        
        # Handle input
        if auto_refresh:
            stdscr.timeout(2000)  # 2 second timeout for auto-refresh
        else:
            stdscr.timeout(-1)  # Blocking
        
        key = stdscr.getch()
        
        if key == -1 and auto_refresh:
            # Timeout - refresh log
            log_path, log_name = log_files[selected_log]
            log_lines = read_log_file(log_path, lines=500, mask=mask_enabled)
            # Auto-scroll to bottom on refresh
            scroll_offset = max(0, len(log_lines) - visible_lines)
        elif key == curses.KEY_UP:
            scroll_offset -= 1
        elif key == curses.KEY_DOWN:
            scroll_offset += 1
        elif key == curses.KEY_PPAGE:  # Page Up
            scroll_offset -= visible_lines
        elif key == curses.KEY_NPAGE:  # Page Down
            scroll_offset += visible_lines
        elif key == curses.KEY_HOME:
            scroll_offset = 0
        elif key == curses.KEY_END:
            scroll_offset = max_scroll
        elif key in [ord('1'), ord('2'), ord('3'), ord('4'), ord('5'), 
                     ord('6'), ord('7'), ord('8'), ord('9')]:
            # Select log file
            log_idx = key - ord('1')
            if log_idx < len(log_files):
                selected_log = log_idx
                scroll_offset = 0
                log_path, log_name = log_files[selected_log]
                log_lines = read_log_file(log_path, lines=500, mask=mask_enabled)
        elif key in [ord('m'), ord('M')]:
            # Toggle masking
            mask_enabled = not mask_enabled
            log_path, log_name = log_files[selected_log]
            log_lines = read_log_file(log_path, lines=500, mask=mask_enabled)
        elif key in [ord('a'), ord('A')]:
            # Toggle auto-refresh
            auto_refresh = not auto_refresh
        elif key in [ord('r'), ord('R')]:
            # Manual refresh
            log_path, log_name = log_files[selected_log]
            log_lines = read_log_file(log_path, lines=500, mask=mask_enabled)
            scroll_offset = 0
        elif key in [ord('q'), ord('Q')]:
            break
    
    stdscr.timeout(-1)  # Reset to blocking
