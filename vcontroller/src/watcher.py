"""
File watcher for CloudStack configuration
"""

import time
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler
from typing import Callable

from .config import CONFIG_PATH, log


class ConfigWatcher(FileSystemEventHandler):
    """Watch for changes to CloudStack config file"""
    
    def __init__(self, callback: Callable):
        self.callback = callback
        self.last_modified = 0
        
    def on_modified(self, event):
        """Handle file modification"""
        if event.src_path == CONFIG_PATH:
            # Debounce - only trigger once per 2 seconds to avoid
            # firing during atomic-write rename sequences.
            current_time = time.time()
            if current_time - self.last_modified > 2:
                self.last_modified = current_time
                log(f"Config file changed: {CONFIG_PATH}")
                self.callback()
    
    def on_created(self, event):
        """Handle file creation"""
        if event.src_path == CONFIG_PATH:
            log(f"Config file created: {CONFIG_PATH}")
            self.callback()


def start_watcher(callback: Callable) -> Observer:
    """Start watching the config file"""
    import os
    
    config_dir = os.path.dirname(CONFIG_PATH)
    
    # Create directory if it doesn't exist
    os.makedirs(config_dir, exist_ok=True)
    
    event_handler = ConfigWatcher(callback)
    observer = Observer()
    observer.schedule(event_handler, config_dir, recursive=False)
    observer.start()
    
    log(f"Started watching: {CONFIG_PATH}")
    return observer
