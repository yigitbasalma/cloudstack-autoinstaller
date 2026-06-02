"""
Structured audit logger for security-relevant events.

Writes JSON-line entries to a dedicated audit log file with automatic
directory creation, file permission enforcement, and size-based rotation.
"""

import json
import os
import sys
from datetime import datetime, timezone

AUDIT_LOG_PATH = "/var/log/vcontroller/audit.log"
MAX_LOG_SIZE = 50 * 1024 * 1024  # 50 MB


def _ensure_log_directory() -> None:
    """Create the log directory if it does not exist."""
    log_dir = os.path.dirname(AUDIT_LOG_PATH)
    os.makedirs(log_dir, exist_ok=True)


def _rotate_if_needed() -> None:
    """Rotate the audit log file if it exceeds MAX_LOG_SIZE.

    Renames the current log to audit.log.1 (overwriting any previous
    rotation) so a fresh file is used for subsequent writes.
    """
    try:
        if os.path.exists(AUDIT_LOG_PATH) and os.path.getsize(AUDIT_LOG_PATH) > MAX_LOG_SIZE:
            rotated_path = AUDIT_LOG_PATH + ".1"
            os.replace(AUDIT_LOG_PATH, rotated_path)
    except OSError:
        pass  # Best-effort rotation; write will still be attempted


def log_event(event_type: str, source_ip: str, outcome: str, detail: str) -> None:
    """Append a JSON-line audit entry to the audit log.

    Creates the log directory if missing. Sets file permissions to 0640.
    Rotates the log when it exceeds 50 MB. On any write failure, logs
    to stderr and returns without raising.

    Args:
        event_type: Category of the event (e.g. 'api_request', 'node_joined').
        source_ip: IP address associated with the event.
        outcome: Result of the event (e.g. 'allowed', 'denied').
        detail: Human-readable description of the event.
    """
    entry = {
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
        "event_type": event_type,
        "source_ip": source_ip,
        "outcome": outcome,
        "detail": detail,
    }
    line = json.dumps(entry, separators=(",", ":")) + "\n"

    try:
        _ensure_log_directory()
        _rotate_if_needed()

        # Use os.open to control permissions on creation
        fd = os.open(AUDIT_LOG_PATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o640)
        try:
            os.write(fd, line.encode("utf-8"))
        finally:
            os.close(fd)
    except Exception as exc:
        print(f"audit_logger: failed to write audit event: {exc}", file=sys.stderr)
