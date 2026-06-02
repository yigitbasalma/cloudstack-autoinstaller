#!/usr/bin/env python3
"""
CloudStack Installation TUI
Simple, production-ready installer for CloudStack clusters
"""

import curses
import sys

from src.config import load_config
from src.dashboard import dashboard
from src.wizard import setup_wizard
from src.views import apply_config
from src.utils import log


def main(stdscr):
    """Main entry point"""
    # Load existing config or run setup
    config = load_config()
    
    if not config:
        log("Starting initial setup wizard")
        config = setup_wizard(stdscr)
        
        # Check if wizard was cancelled - restart wizard instead of exiting
        if not config or len(config) == 0:
            log("Setup wizard cancelled, restarting...")
            return main(stdscr)
        
        apply_config(stdscr, config)
    
    # Show dashboard - loop forever
    log("Starting dashboard")
    while True:
        try:
            dashboard(stdscr, config)
            # If dashboard returns, restart it (no exit to shell)
            log("Dashboard exited, restarting...")
        except KeyboardInterrupt:
            # Prevent Ctrl+C from exiting
            log("Keyboard interrupt caught, continuing...")
            continue
        except Exception as e:
            log(f"Dashboard error: {e}, restarting...")
            continue


if __name__ == "__main__":
    try:
        # Disable Ctrl+C and Ctrl+Z
        curses.wrapper(main)
    except KeyboardInterrupt:
        # Restart if somehow interrupted
        print("\nRestarting TUI...")
        curses.wrapper(main)
    except Exception as e:
        print(f"\nFatal error: {e}")
        print("Restarting TUI...")
        from src.utils import log
        log(f"Fatal error: {e}")
        # Restart on any error
        curses.wrapper(main)
