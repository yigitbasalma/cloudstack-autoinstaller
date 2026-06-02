# Feature: cluster-security-hardening
"""
Unit tests for the audit_logger module.

Covers: log_event JSON structure, directory creation, file permissions,
log rotation at 50 MB, and graceful error handling.
"""

import json
import os
import stat
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))

import src.audit_logger as audit_module


class TestLogEvent:
    """Tests for log_event() core behaviour."""

    def setup_method(self):
        self._tmp_dir = tempfile.mkdtemp()
        self._log_path = os.path.join(self._tmp_dir, "vcontroller", "audit.log")
        self._orig_path = audit_module.AUDIT_LOG_PATH
        audit_module.AUDIT_LOG_PATH = self._log_path

    def teardown_method(self):
        audit_module.AUDIT_LOG_PATH = self._orig_path
        # Clean up temp files
        import shutil
        shutil.rmtree(self._tmp_dir, ignore_errors=True)

    def test_creates_directory_and_file(self):
        """log_event creates the log directory and file if missing."""
        assert not os.path.exists(self._log_path)
        audit_module.log_event("test_event", "10.0.0.1", "success", "unit test")
        assert os.path.exists(self._log_path)

    def test_writes_valid_json_line(self):
        """Each call appends exactly one valid JSON line."""
        audit_module.log_event("api_request", "192.168.1.50", "denied", "Missing auth header")
        with open(self._log_path, "r") as f:
            lines = f.readlines()
        assert len(lines) == 1
        entry = json.loads(lines[0])
        assert set(entry.keys()) == {"timestamp", "event_type", "source_ip", "outcome", "detail"}
        assert entry["event_type"] == "api_request"
        assert entry["source_ip"] == "192.168.1.50"
        assert entry["outcome"] == "denied"
        assert entry["detail"] == "Missing auth header"

    def test_timestamp_is_iso8601_utc(self):
        """Timestamp ends with Z and is parseable as ISO 8601."""
        audit_module.log_event("test", "10.0.0.1", "ok", "ts check")
        with open(self._log_path, "r") as f:
            entry = json.loads(f.readline())
        ts = entry["timestamp"]
        assert ts.endswith("Z"), f"Timestamp should end with Z: {ts}"
        # Should be parseable (strip trailing Z for fromisoformat)
        from datetime import datetime
        datetime.fromisoformat(ts.replace("Z", "+00:00"))

    def test_file_permissions_0640(self):
        """Audit log file is created with permissions 0640."""
        audit_module.log_event("test", "10.0.0.1", "ok", "perms check")
        file_perms = stat.S_IMODE(os.stat(self._log_path).st_mode)
        assert file_perms == 0o640, f"Expected 0640, got {oct(file_perms)}"

    def test_multiple_events_append(self):
        """Multiple calls append separate JSON lines."""
        for i in range(3):
            audit_module.log_event("evt", "10.0.0.1", "ok", f"line {i}")
        with open(self._log_path, "r") as f:
            lines = f.readlines()
        assert len(lines) == 3
        for line in lines:
            json.loads(line)  # each must be valid JSON

    def test_rotation_at_50mb(self):
        """Log is rotated when it exceeds 50 MB."""
        orig_max = audit_module.MAX_LOG_SIZE
        audit_module.MAX_LOG_SIZE = 1024  # 1 KB for testing
        try:
            # Write enough to exceed 1 KB
            big_detail = "x" * 512
            for _ in range(5):
                audit_module.log_event("test", "10.0.0.1", "ok", big_detail)

            # After rotation, the .1 file should exist
            rotated = self._log_path + ".1"
            assert os.path.exists(rotated), "Rotated log file should exist"
            # The main log should be smaller than the rotated one
            # (it was just created fresh after rotation)
            assert os.path.getsize(self._log_path) < os.path.getsize(rotated)
        finally:
            audit_module.MAX_LOG_SIZE = orig_max

    def test_graceful_failure_on_write_error(self, capsys):
        """Write failures log to stderr and don't raise."""
        # Point to an impossible path
        audit_module.AUDIT_LOG_PATH = "/proc/nonexistent/impossible/audit.log"
        # Should not raise
        audit_module.log_event("test", "10.0.0.1", "ok", "should not crash")
        captured = capsys.readouterr()
        assert "failed to write audit event" in captured.err
