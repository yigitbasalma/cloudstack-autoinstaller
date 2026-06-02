# Feature: cluster-security-hardening
"""
Property-based tests for the audit_logger module.

This file covers Property 11 from the design document.
"""

import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))

from hypothesis import given, settings
from hypothesis import strategies as st

import src.audit_logger as audit_module


# --- Hypothesis strategies ---

# Arbitrary non-empty text strings for audit fields
audit_text = st.text(min_size=1, max_size=200)


# --- Property 11: Audit log entry structure ---


@given(
    event_type=audit_text,
    source_ip=audit_text,
    outcome=audit_text,
    detail=audit_text,
)
@settings(max_examples=100)
def test_property11_audit_log_entry_structure(event_type, source_ip, outcome, detail):
    """
    **Validates: Requirements 10.1**

    For any event_type, source_ip, outcome, and detail, the JSON line written
    by log_event() is valid JSON with exactly the fields: timestamp,
    event_type, source_ip, outcome, detail — and the values match what was
    passed in.
    """
    tmp_dir = tempfile.mkdtemp()
    log_path = os.path.join(tmp_dir, "audit.log")
    original_path = audit_module.AUDIT_LOG_PATH
    audit_module.AUDIT_LOG_PATH = log_path
    try:
        audit_module.log_event(event_type, source_ip, outcome, detail)

        with open(log_path, "r", encoding="utf-8") as f:
            raw = f.readline()

        # Must be valid JSON
        entry = json.loads(raw)

        # Must have exactly the expected fields
        expected_fields = {"timestamp", "event_type", "source_ip", "outcome", "detail"}
        assert set(entry.keys()) == expected_fields, (
            f"Expected fields {expected_fields}, got {set(entry.keys())}"
        )

        # Values must match what was passed in
        assert entry["event_type"] == event_type
        assert entry["source_ip"] == source_ip
        assert entry["outcome"] == outcome
        assert entry["detail"] == detail

        # Timestamp must be a non-empty string
        assert isinstance(entry["timestamp"], str) and len(entry["timestamp"]) > 0
    finally:
        audit_module.AUDIT_LOG_PATH = original_path
        shutil.rmtree(tmp_dir, ignore_errors=True)
