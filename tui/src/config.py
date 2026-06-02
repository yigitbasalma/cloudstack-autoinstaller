"""
Configuration management for CloudStack installer
"""

import os
import yaml
from typing import Dict, Optional

# Configuration paths
CONFIG_PATH = "/etc/cloudstack/config.yaml"
LOG_PATH = "/var/log/cloudstack-installer.log"


def save_config(config: Dict) -> bool:
    """Save configuration to file"""
    try:
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        with open(CONFIG_PATH, 'w') as f:
            yaml.dump(config, f, default_flow_style=False)
        from src.utils import log
        log(f"Configuration saved: {config}")
        return True
    except Exception as e:
        from src.utils import log
        log(f"Failed to save config: {e}")
        return False


def load_config() -> Optional[Dict]:
    """Load configuration from file"""
    try:
        if os.path.exists(CONFIG_PATH):
            with open(CONFIG_PATH) as f:
                return yaml.safe_load(f)
    except Exception as e:
        from src.utils import log
        log(f"Failed to load config: {e}")
    return None
