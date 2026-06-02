"""
Reusable UI components for curses interface
"""

import curses
from typing import Callable, Optional, List


def safe_addstr(stdscr, y: int, x: int, text: str, attr=0):
    """Safely add string to screen with boundary checking"""
    try:
        h, w = stdscr.getmaxyx()
        if y < h and x < w:
            # Truncate text if it exceeds screen width
            max_len = w - x - 1
            if len(text) > max_len:
                text = text[:max_len]
            stdscr.addstr(y, x, text, attr)
    except curses.error:
        pass  # Silently ignore curses errors


def show_message(stdscr, title: str, message: str, wait: bool = True):
    """Display a message box"""
    stdscr.clear()
    h, w = stdscr.getmaxyx()
    
    safe_addstr(stdscr, h // 2 - 2, 2, title, curses.A_BOLD)
    safe_addstr(stdscr, h // 2, 2, message)
    
    if wait:
        safe_addstr(stdscr, h // 2 + 2, 2, "Press any key to continue...")
        stdscr.refresh()
        stdscr.getch()
    else:
        stdscr.refresh()


def menu_select(stdscr, title: str, options: list, allow_back: bool = False) -> Optional[str]:
    """Display menu and return selected option, or None if user goes back"""
    curses.curs_set(0)
    stdscr.timeout(-1)  # Make getch() blocking
    current = 0

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        
        safe_addstr(stdscr, 2, 2, title, curses.A_BOLD)
        safe_addstr(stdscr, 3, 2, "=" * min(len(title), w - 4))
        
        for idx, option in enumerate(options):
            y = 5 + idx
            if y >= h - 4:  # Leave space for footer
                break
            if idx == current:
                safe_addstr(stdscr, y, 4, f"> {option}", curses.A_REVERSE)
            else:
                safe_addstr(stdscr, y, 4, f"  {option}")
        
        footer_text = "Use ↑↓ arrows, Enter to select"
        if allow_back:
            footer_text += ", B to go back"
        safe_addstr(stdscr, h - 2, 2, footer_text)
        stdscr.refresh()
        
        key = stdscr.getch()
        
        if key == curses.KEY_UP and current > 0:
            current -= 1
        elif key == curses.KEY_DOWN and current < len(options) - 1:
            current += 1
        elif key in [10, 13]:  # Enter
            return options[current]
        elif allow_back and key in [ord('b'), ord('B'), curses.KEY_BACKSPACE, 127]:
            return None


def multi_select(stdscr, title: str, options: list, min_select: int = 2, allow_back: bool = False) -> Optional[List[str]]:
    """Display menu with multi-select and return selected options, or None if user goes back"""
    curses.curs_set(0)
    stdscr.timeout(-1)  # Make getch() blocking
    current = 0
    selected = []

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        
        safe_addstr(stdscr, 2, 2, title, curses.A_BOLD)
        safe_addstr(stdscr, 3, 2, "=" * min(len(title), w - 4))
        
        for idx, option in enumerate(options):
            y = 5 + idx
            if y >= h - 6:  # Leave space for footer
                break
            checkbox = "[X]" if option in selected else "[ ]"
            
            if idx == current:
                safe_addstr(stdscr, y, 4, f"> {checkbox} {option}", curses.A_REVERSE)
            else:
                safe_addstr(stdscr, y, 4, f"  {checkbox} {option}")
        
        safe_addstr(stdscr, h - 4, 2, f"Selected: {len(selected)} interface(s)")
        footer_text = "Use ↑↓ arrows, Space to toggle, Enter to confirm"
        if allow_back:
            footer_text += ", B to go back"
        safe_addstr(stdscr, h - 3, 2, footer_text)
        stdscr.refresh()
        
        key = stdscr.getch()
        
        if key == curses.KEY_UP and current > 0:
            current -= 1
        elif key == curses.KEY_DOWN and current < len(options) - 1:
            current += 1
        elif key == ord(' '):  # Space to toggle
            if options[current] in selected:
                selected.remove(options[current])
            else:
                selected.append(options[current])
        elif key in [10, 13]:  # Enter
            if len(selected) >= min_select:
                return selected
            else:
                show_message(stdscr, "Error", 
                           f"Please select at least {min_select} interfaces for bonding")
                continue
        elif allow_back and key in [ord('b'), ord('B'), curses.KEY_BACKSPACE, 127]:
            return None


def input_field(stdscr, label: str, validator: Callable = None, 
                error_msg: str = "Invalid input", allow_empty: bool = False, 
                allow_back: bool = False) -> Optional[str]:
    """Get validated input from user"""
    
    # Reset to blocking mode — the dashboard sets a 1s timeout for its
    # refresh loop and that leaks into every subsequent getch/getstr call,
    # causing them to return immediately with -1 / empty data.
    stdscr.timeout(-1)
    
    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        
        safe_addstr(stdscr, h // 2 - 3, 2, "CloudStack Installer", curses.A_BOLD)
        safe_addstr(stdscr, h // 2 - 1, 2, label)
        safe_addstr(stdscr, h // 2, 2, "> ")
        
        footer_text = "Press Ctrl+C to cancel"
        if allow_back:
            footer_text += ", ESC to go back"
        safe_addstr(stdscr, h - 2, 2, footer_text, curses.A_DIM)
        
        # Move cursor to input position
        stdscr.move(h // 2, 4)
        stdscr.refresh()
        
        # Enable special keys
        stdscr.keypad(True)
        curses.curs_set(1)
        
        # Get first character to check for ESC
        try:
            first_char = stdscr.getch()
            
            # Ignore timeout returns (-1)
            if first_char == -1:
                continue
            
            # Check for ESC key (27)
            if allow_back and first_char == 27:
                curses.curs_set(0)
                return "<<BACK>>"
            
            # Check for Ctrl+C (3)
            if first_char == 3:
                curses.curs_set(0)
                return None
            
            # Check for Enter key — treat as empty submission
            if first_char in (10, 13, curses.KEY_ENTER):
                curses.curs_set(0)
                if allow_empty:
                    return ""
                safe_addstr(stdscr, h // 2 + 2, 2, "Input cannot be empty. Press any key...", curses.A_BOLD)
                stdscr.refresh()
                stdscr.getch()
                continue
            
            # Regular input - handle first character
            curses.echo()
            
            # If it's a printable character, add it
            if 32 <= first_char <= 126:
                stdscr.addch(first_char)
                first_str = chr(first_char)
            else:
                first_str = ''
            
            # Get rest of input
            max_input = min(59, w - 6)  # Leave room for what we already typed
            try:
                rest = stdscr.getstr(max_input).decode().strip()
            except:
                rest = ''
            
            value = (first_str + rest).strip()
            
            curses.noecho()
            curses.curs_set(0)
            
        except KeyboardInterrupt:
            curses.noecho()
            curses.curs_set(0)
            return None
        except Exception as e:
            curses.noecho()
            curses.curs_set(0)
            continue
        
        # Empty check
        if not value:
            if allow_empty:
                return ""
            safe_addstr(stdscr, h // 2 + 2, 2, "Input cannot be empty. Press any key...", curses.A_BOLD)
            stdscr.refresh()
            stdscr.getch()
            continue
        
        # Validation
        if validator and not validator(value):
            safe_addstr(stdscr, h // 2 + 2, 2, f"{error_msg}. Press any key...", curses.A_BOLD)
            stdscr.refresh()
            stdscr.getch()
            continue
        
        return value


def confirm_config(stdscr, config: dict) -> bool:
    """Show configuration summary and confirm"""
    stdscr.timeout(-1)  # Ensure blocking mode
    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        
        safe_addstr(stdscr, 2, 2, "Configuration Summary", curses.A_BOLD)
        safe_addstr(stdscr, 3, 2, "=" * min(50, w - 4))
        
        row = 5
        for key, value in config.items():
            if row >= h - 8:  # Leave space for footer
                break
            display_key = key.replace('_', ' ').title()
            display_value = str(value)
            if isinstance(value, list):
                display_value = ', '.join(value)
            safe_addstr(stdscr, row, 4, f"{display_key}: {display_value}")
            row += 1
        
        safe_addstr(stdscr, row + 2, 2, "=" * min(50, w - 4))
        safe_addstr(stdscr, row + 4, 4, "[Y] Apply configuration")
        safe_addstr(stdscr, row + 5, 4, "[N] Start over")
        stdscr.refresh()
        
        key = stdscr.getch()
        
        if key in [ord('y'), ord('Y')]:
            return True
        elif key in [ord('n'), ord('N')]:
            return False
