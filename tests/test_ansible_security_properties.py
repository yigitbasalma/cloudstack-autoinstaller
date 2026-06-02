# Feature: cluster-security-hardening
"""
Property-based tests for Ansible security hardening.

This file covers Property 8 from the design document:
  Ansible extra-vars via temp file — command contains `-e @<path>`
  and no inline password values.
"""

import json
import os
import stat
import sys
from unittest.mock import MagicMock, patch

# Add vcontroller to sys.path and clear cached src modules to avoid
# namespace collision with tui/src when running the full test suite.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))
for _k in list(sys.modules.keys()):
    if _k.startswith("src.") or _k == "src":
        sys.modules.pop(_k, None)

from hypothesis import given, settings, assume
from hypothesis import strategies as st

from src.ansible_manager import AnsibleManager, EXTRA_VARS_TMP_DIR

# Save a direct reference to the vcontroller ansible_manager module at import time,
# before other test files can re-import tui/src and shadow the namespace.
import src.ansible_manager as _am_module


# --- Hypothesis strategies ---

# Password-like values: non-empty strings that could be secrets
password_values = st.text(
    alphabet=st.characters(whitelist_categories=("L", "N", "P", "S")),
    min_size=1,
    max_size=50,
)

# Keys that look like they hold passwords/secrets
password_keys = st.sampled_from([
    "mysql_root_password",
    "mysql_cloud_password",
    "admin_password",
    "secret_key",
    "api_token",
    "db_password",
])

# Extra-vars dict: at least one password-like key with a password-like value
extra_vars_dict = st.dictionaries(
    password_keys,
    password_values,
    min_size=1,
    max_size=5,
)


# --- Property 8: Ansible extra-vars via temp file ---


@given(extra_vars=extra_vars_dict)
@settings(max_examples=100)
def test_property8_extra_vars_via_temp_file(extra_vars):
    """
    **Validates: Requirements 8.1**

    For any extra-vars dict with password-like values, the constructed
    ansible command contains `-e @<path>` (file reference) and does not
    contain any password values as inline arguments.
    """
    captured_cmd = {}
    written_files = {}

    original_open = os.open
    original_fdopen = os.fdopen

    def mock_os_open(path, flags, mode=0o777):
        """Track temp file creation and permissions."""
        if EXTRA_VARS_TMP_DIR in str(path):
            written_files["path"] = path
            written_files["mode"] = mode
            # Return a fake fd
            return 999
        return original_open(path, flags, mode)

    def mock_os_fdopen(fd, mode='r'):
        """Capture JSON written to the temp file."""
        if fd == 999:
            mock_file = MagicMock()
            written_files["content"] = None

            def capture_dump(data, f):
                written_files["content"] = data

            # Return a context manager that captures json.dump calls
            mock_file.__enter__ = MagicMock(return_value=mock_file)
            mock_file.__exit__ = MagicMock(return_value=False)
            return mock_file
        return original_fdopen(fd, mode)

    def mock_subprocess_run(cmd, **kwargs):
        """Capture the command without executing."""
        captured_cmd["cmd"] = cmd
        mock_result = MagicMock()
        mock_result.stdout = "ok"
        mock_result.returncode = 0
        return mock_result

    manager = AnsibleManager(playbook_dir="/tmp/test-playbooks")

    with patch("os.path.exists", return_value=True), \
         patch("os.makedirs"), \
         patch("os.open", side_effect=mock_os_open), \
         patch("os.fdopen", side_effect=mock_os_fdopen), \
         patch("json.dump", side_effect=lambda data, f: written_files.update({"content": data})), \
         patch("subprocess.run", side_effect=mock_subprocess_run), \
         patch("os.unlink"):

        result = manager.run_playbook("test-playbook.yml", extra_vars=extra_vars)

    cmd = captured_cmd.get("cmd", [])
    cmd_str = " ".join(cmd)

    # 1. Command must contain `-e @<path>` (file reference, not inline)
    has_file_ref = any(
        arg.startswith("@") for i, arg in enumerate(cmd) if i > 0 and cmd[i - 1] == "-e"
    )
    assert has_file_ref, (
        f"Command must use '-e @<path>' for extra-vars, got: {cmd_str}"
    )

    # 2. None of the password values appear as inline key=value arguments
    for key, value in extra_vars.items():
        if not value:
            continue
        for arg in cmd:
            # The value should not appear inline in any argument as key=value form
            # (it's okay if it appears inside the @<path> reference filename)
            if arg.startswith("@"):
                continue
            # Check for explicit key=value patterns that would leak secrets
            assert f"{key}={value}" not in arg, (
                f"Password value for '{key}' found inline in command arg: {arg!r}"
            )

    # 3. Temp file was created with 0600 permissions
    assert written_files.get("mode") == 0o600, (
        f"Temp file permissions should be 0o600, got {oct(written_files.get('mode', 0))}"
    )

    # 4. The temp file path is in the expected directory
    tmp_path = written_files.get("path", "")
    assert EXTRA_VARS_TMP_DIR in tmp_path, (
        f"Temp file should be in {EXTRA_VARS_TMP_DIR}, got: {tmp_path}"
    )


# --- Property 9: Ansible temp file cleanup ---

# Strategy for arbitrary extra-vars dicts (keys are simple strings, values are strings/ints/bools)
arbitrary_extra_vars = st.dictionaries(
    st.text(
        alphabet=st.characters(whitelist_categories=("L", "N"), min_codepoint=65, max_codepoint=122),
        min_size=1,
        max_size=20,
    ),
    st.one_of(
        st.text(min_size=0, max_size=50),
        st.integers(min_value=-1000, max_value=1000),
        st.booleans(),
    ),
    min_size=1,
    max_size=5,
)


@given(extra_vars=arbitrary_extra_vars)
@settings(max_examples=100)
def test_property9_temp_file_cleanup_on_success(extra_vars):
    """
    **Validates: Requirements 8.2**

    For any extra-vars dict, after run_playbook() returns successfully,
    no temp files remain in the tmp directory.
    """
    import shutil
    import tempfile

    # Use a real temp directory instead of the production path
    tmp_dir = tempfile.mkdtemp()
    try:
        def mock_subprocess_run(cmd, **kwargs):
            mock_result = MagicMock()
            mock_result.stdout = "ok"
            mock_result.returncode = 0
            return mock_result

        manager = AnsibleManager(playbook_dir="/tmp/test-playbooks")

        with patch.object(_am_module, "EXTRA_VARS_TMP_DIR", tmp_dir), \
             patch("os.path.exists", return_value=True), \
             patch("subprocess.run", side_effect=mock_subprocess_run):
            manager.run_playbook("test-playbook.yml", extra_vars=extra_vars)

        # After run_playbook returns, the tmp directory should have no files
        if os.path.exists(tmp_dir):
            remaining = os.listdir(tmp_dir)
            assert remaining == [], (
                f"Temp files remain after successful run_playbook(): {remaining}"
            )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


@given(extra_vars=arbitrary_extra_vars)
@settings(max_examples=100)
def test_property9_temp_file_cleanup_on_failure(extra_vars):
    """
    **Validates: Requirements 8.2**

    For any extra-vars dict, after run_playbook() returns due to a
    CalledProcessError, no temp files remain in the tmp directory.
    """
    import shutil
    import subprocess as sp
    import tempfile

    # Use a real temp directory instead of the production path
    tmp_dir = tempfile.mkdtemp()
    try:
        def mock_subprocess_run_fail(cmd, **kwargs):
            raise sp.CalledProcessError(
                returncode=1, cmd=cmd, output="", stderr="playbook failed"
            )

        manager = AnsibleManager(playbook_dir="/tmp/test-playbooks")

        with patch.object(_am_module, "EXTRA_VARS_TMP_DIR", tmp_dir), \
             patch("os.path.exists", return_value=True), \
             patch("subprocess.run", side_effect=mock_subprocess_run_fail):
            manager.run_playbook("test-playbook.yml", extra_vars=extra_vars)

        # After run_playbook returns (even on failure), no temp files should remain
        if os.path.exists(tmp_dir):
            remaining = os.listdir(tmp_dir)
            assert remaining == [], (
                f"Temp files remain after failed run_playbook(): {remaining}"
            )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
