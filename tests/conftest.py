"""
Shared test configuration.

Stubs system-level C-extension dependencies that are unavailable in the
test environment (they are only present on the hypervisor hosts).
"""

import sys
from unittest.mock import MagicMock

for _mod in ("libvirt", "watchdog", "watchdog.observers", "watchdog.events", "psutil"):
    if _mod not in sys.modules:
        sys.modules[_mod] = MagicMock()
