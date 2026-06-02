"""
Unit tests for specific migration failure scenarios in VMRebalancer.migrate_vm.

Validates: Requirements 4.2, 4.3, 4.4, 4.5

Each test mocks the low-level helpers (_run_ssh, _run_scp, _is_vm_running)
to simulate a failure at a specific migration step and verifies that the
correct rollback actions are taken.
"""

import sys
import os
from unittest.mock import MagicMock, patch, call

# Stub out libvirt before importing rebalancer
if "libvirt" not in sys.modules:
    sys.modules["libvirt"] = MagicMock()

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))
for _k in list(sys.modules.keys()):
    if _k.startswith("src.") or _k == "src":
        sys.modules.pop(_k, None)

import src.rebalancer as _rebalancer_mod
from src.rebalancer import VMRebalancer


VM_NAME = "cloudstack-management-1"
SOURCE = "10.0.0.1"
DEST = "10.0.0.2"
SSH_KEY = "/root/.ssh/id_rsa"
DISK_PATH = f"/var/lib/libvirt/images/{VM_NAME}.qcow2"
FAKE_DISK_SIZE = "10737418240"
FAKE_DISK_MD5 = "d41d8cd98f00b204e9800998ecf8427e"


def _disk_verify_response(command):
    """Return fake stat/md5sum responses for disk verification."""
    if "stat -c %s" in command:
        return _ok(stdout=FAKE_DISK_SIZE)
    if "md5sum" in command:
        return _ok(stdout=f"{FAKE_DISK_MD5}  {DISK_PATH}")
    return None


def _ok(returncode=0, stdout="", stderr=""):
    """Helper to build a successful subprocess result mock."""
    r = MagicMock()
    r.returncode = returncode
    r.stdout = stdout
    r.stderr = stderr
    return r


def _fail(returncode=1, stdout="", stderr="error"):
    """Helper to build a failed subprocess result mock."""
    return _ok(returncode=returncode, stdout=stdout, stderr=stderr)


def _make_rebalancer():
    """Create a VMRebalancer with libvirt connection stubbed out."""
    with patch.object(VMRebalancer, "__init__", lambda self: None):
        rb = VMRebalancer()
        rb.local_conn = None
        return rb


class TestShutdownSucceedsCopyFails:
    """
    **Validates: Requirements 4.2**

    When the VM shutdown step succeeds but the disk copy fails,
    the rollback handler SHALL restart the VM on the source node.
    """

    @patch.object(_rebalancer_mod, "get_ssh_private_key_path", return_value=SSH_KEY)
    @patch.object(_rebalancer_mod, "log")
    def test_copy_fails_restarts_vm_on_source(self, mock_log, mock_key):
        rb = _make_rebalancer()

        # Track all _run_ssh calls to verify rollback
        ssh_calls = []

        def fake_run_ssh(host, command, key, timeout=30, capture_output=False):
            ssh_calls.append((host, command))
            # Step 1: shutdown succeeds
            if "virsh shutdown" in command:
                return _ok()
            # Shutdown polling: report shut off immediately
            if "virsh domstate" in command and host == SOURCE:
                return _ok(stdout="shut off")
            # Step 2: dumpxml succeeds
            if "virsh dumpxml" in command:
                return _ok(stdout="<domain>...</domain>")
            # Rollback: restart on source
            if "virsh start" in command and host == SOURCE:
                return _ok()
            return _disk_verify_response(command) or _ok()

        def fake_run_scp(src_host, src_path, dst_host, dst_path, key, timeout=300, **kwargs):
            # Step 3: copy fails
            return _fail()

        rb._run_ssh = fake_run_ssh
        rb._run_scp = fake_run_scp

        with patch("time.sleep"):
            result = rb.migrate_vm(VM_NAME, SOURCE, DEST)

        assert result is False

        # Verify rollback: VM was restarted on source
        restart_calls = [
            (h, c) for h, c in ssh_calls
            if h == SOURCE and f"virsh start {VM_NAME}" in c
        ]
        assert len(restart_calls) == 1, "Expected VM to be restarted on source after copy failure"


class TestDiskChecksumMismatch:
    """
    When the disk copy succeeds but the md5sum does not match,
    the migration SHALL abort, clean up the destination disk,
    and rollback (restart VM on source).
    """

    @patch.object(_rebalancer_mod, "get_ssh_private_key_path", return_value=SSH_KEY)
    @patch.object(_rebalancer_mod, "log")
    def test_checksum_mismatch_aborts_and_rolls_back(self, mock_log, mock_key):
        rb = _make_rebalancer()

        ssh_calls = []

        def fake_run_ssh(host, command, key, timeout=30, capture_output=False):
            ssh_calls.append((host, command))
            if "virsh shutdown" in command:
                return _ok()
            if "virsh domstate" in command and host == SOURCE:
                return _ok(stdout="shut off")
            if "virsh dumpxml" in command:
                return _ok(stdout="<domain>...</domain>")
            # stat returns same size on both
            if "stat -c %s" in command:
                return _ok(stdout=FAKE_DISK_SIZE)
            # md5sum returns different hashes
            if "md5sum" in command and host == SOURCE:
                return _ok(stdout=f"aaa111  {DISK_PATH}")
            if "md5sum" in command and host == DEST:
                return _ok(stdout=f"bbb222  {DISK_PATH}")
            return _ok()

        def fake_run_scp(src_host, src_path, dst_host, dst_path, key, timeout=300, **kwargs):
            return _ok()

        rb._run_ssh = fake_run_ssh
        rb._run_scp = fake_run_scp

        with patch("time.sleep"):
            result = rb.migrate_vm(VM_NAME, SOURCE, DEST)

        assert result is False

        # Verify destination disk was cleaned up
        rm_calls = [
            (h, c) for h, c in ssh_calls
            if h == DEST and f"rm -f {DISK_PATH}" in c
        ]
        assert len(rm_calls) >= 1, "Expected corrupted disk to be removed from destination"

        # Verify rollback: VM restarted on source
        restart_calls = [
            (h, c) for h, c in ssh_calls
            if h == SOURCE and f"virsh start {VM_NAME}" in c
        ]
        assert len(restart_calls) == 1, "Expected VM to be restarted on source"


class TestCopySucceedsDefineFails:
    """
    **Validates: Requirements 4.3**

    When the disk copy succeeds but defining the VM on the destination fails,
    the rollback handler SHALL remove the copied disk from the destination
    and restart the VM on the source.
    """

    @patch.object(_rebalancer_mod, "get_ssh_private_key_path", return_value=SSH_KEY)
    @patch.object(_rebalancer_mod, "log")
    def test_define_fails_removes_disk_and_restarts(self, mock_log, mock_key):
        rb = _make_rebalancer()

        ssh_calls = []

        def fake_run_ssh(host, command, key, timeout=30, capture_output=False):
            ssh_calls.append((host, command))
            if "virsh shutdown" in command:
                return _ok()
            if "virsh domstate" in command and host == SOURCE:
                return _ok(stdout="shut off")
            if "virsh dumpxml" in command:
                return _ok(stdout="<domain>...</domain>")
            # Step 5: define on destination fails
            if "virsh define" in command and host == DEST:
                return _fail()
            # Rollback actions succeed
            return _disk_verify_response(command) or _ok()

        def fake_run_scp(src_host, src_path, dst_host, dst_path, key, timeout=300, **kwargs):
            return _ok()

        rb._run_ssh = fake_run_ssh
        rb._run_scp = fake_run_scp

        with patch("time.sleep"):
            result = rb.migrate_vm(VM_NAME, SOURCE, DEST)

        assert result is False

        # Verify rollback: disk removed from destination
        rm_calls = [
            (h, c) for h, c in ssh_calls
            if h == DEST and f"rm -f {DISK_PATH}" in c
        ]
        assert len(rm_calls) >= 1, "Expected disk to be removed from destination"

        # Verify rollback: VM restarted on source
        restart_calls = [
            (h, c) for h, c in ssh_calls
            if h == SOURCE and f"virsh start {VM_NAME}" in c
        ]
        assert len(restart_calls) == 1, "Expected VM to be restarted on source"

        # Verify rollback order: disk removal before restart (reverse of recording)
        rm_idx = ssh_calls.index(rm_calls[0])
        restart_idx = ssh_calls.index(restart_calls[0])
        assert rm_idx < restart_idx, "Disk removal should happen before restart (reverse order)"


class TestDefineSucceedsStartFails:
    """
    **Validates: Requirements 4.4**

    When the VM is defined on the destination but fails to start,
    the rollback handler SHALL undefine the VM on the destination
    and restart the VM on the source node.
    """

    @patch.object(_rebalancer_mod, "get_ssh_private_key_path", return_value=SSH_KEY)
    @patch.object(_rebalancer_mod, "log")
    def test_start_fails_undefines_dest_and_restarts_source(self, mock_log, mock_key):
        rb = _make_rebalancer()

        ssh_calls = []

        def fake_run_ssh(host, command, key, timeout=30, capture_output=False):
            ssh_calls.append((host, command))
            if "virsh shutdown" in command:
                return _ok()
            if "virsh domstate" in command and host == SOURCE:
                return _ok(stdout="shut off")
            if "virsh dumpxml" in command:
                return _ok(stdout="<domain>...</domain>")
            if "virsh define" in command and host == DEST:
                return _ok()
            # Step 6: start on destination fails
            if "virsh start" in command and host == DEST:
                return _fail()
            # Rollback actions succeed
            return _disk_verify_response(command) or _ok()

        def fake_run_scp(src_host, src_path, dst_host, dst_path, key, timeout=300, **kwargs):
            return _ok()

        rb._run_ssh = fake_run_ssh
        rb._run_scp = fake_run_scp

        with patch("time.sleep"):
            result = rb.migrate_vm(VM_NAME, SOURCE, DEST)

        assert result is False

        # Verify rollback: undefine on destination
        undefine_calls = [
            (h, c) for h, c in ssh_calls
            if h == DEST and f"virsh undefine {VM_NAME}" in c
        ]
        assert len(undefine_calls) == 1, "Expected VM to be undefined on destination"

        # Verify rollback: disk removed from destination
        rm_calls = [
            (h, c) for h, c in ssh_calls
            if h == DEST and f"rm -f {DISK_PATH}" in c
        ]
        assert len(rm_calls) == 1, "Expected disk to be removed from destination"

        # Verify rollback: VM restarted on source
        restart_calls = [
            (h, c) for h, c in ssh_calls
            if h == SOURCE and f"virsh start {VM_NAME}" in c
        ]
        assert len(restart_calls) == 1, "Expected VM to be restarted on source"

        # Verify rollback order: undefine → rm disk → restart (reverse of recording)
        undef_idx = ssh_calls.index(undefine_calls[0])
        rm_idx = ssh_calls.index(rm_calls[0])
        restart_idx = ssh_calls.index(restart_calls[0])
        assert undef_idx < rm_idx < restart_idx, (
            "Rollback order should be: undefine dest → remove disk → restart source"
        )




class TestAllStepsSucceed:
    """
    **Validates: Requirements 4.5**

    When all migration steps succeed, the rebalancer SHALL undefine the VM
    on the source node only after confirming the VM is running on the
    destination.
    """

    @patch("os.path.ismount", return_value=False)
    @patch.object(_rebalancer_mod, "get_vm_base_path", return_value="/var/lib/libvirt/images")
    @patch.object(_rebalancer_mod, "get_ssh_private_key_path", return_value=SSH_KEY)
    @patch.object(_rebalancer_mod, "log")
    def test_success_undefines_source_after_confirming_running(self, mock_log, mock_key, mock_base, mock_mount):
        rb = _make_rebalancer()
        rb.vm_placement_registry = None

        ssh_calls = []
        is_running_checked = []

        def fake_run_ssh(host, command, key, timeout=30, capture_output=False):
            ssh_calls.append((host, command))
            if "virsh shutdown" in command:
                return _ok()
            if "virsh domstate" in command and host == SOURCE:
                return _ok(stdout="shut off")
            if "virsh dumpxml" in command:
                return _ok(stdout="<domain>...</domain>")
            if "virsh define" in command:
                return _ok()
            if "virsh start" in command:
                return _ok()
            if "virsh domstate" in command:
                return _ok(stdout="running")
            if "virsh undefine" in command:
                return _ok()
            return _disk_verify_response(command) or _ok()

        def fake_run_scp(src_host, src_path, dst_host, dst_path, key, timeout=300, **kwargs):
            return _ok()

        def fake_is_vm_running(host, vm_name, key):
            is_running_checked.append((host, vm_name))
            return True

        rb._run_ssh = fake_run_ssh
        rb._run_scp = fake_run_scp
        rb._is_vm_running = fake_is_vm_running

        with patch("time.sleep"):
            result = rb.migrate_vm(VM_NAME, SOURCE, DEST)

        assert result is True

        # Verify _is_vm_running was called on destination before undefine
        assert len(is_running_checked) == 1
        assert is_running_checked[0] == (DEST, VM_NAME)

        # Verify undefine on source happened
        undefine_source = [
            (h, c) for h, c in ssh_calls
            if h == SOURCE and f"virsh undefine {VM_NAME}" in c
        ]
        assert len(undefine_source) == 1, "Expected VM to be undefined on source"

        # Verify autostart was enabled on destination
        autostart_calls = [
            (h, c) for h, c in ssh_calls
            if h == DEST and f"virsh autostart {VM_NAME}" in c
        ]
        assert len(autostart_calls) == 1, "Expected autostart to be enabled on destination"

        # Verify autostart happened BEFORE undefine on source
        autostart_idx = ssh_calls.index(autostart_calls[0])
        undefine_idx = ssh_calls.index(undefine_source[0])
        assert autostart_idx < undefine_idx, "Autostart should happen before undefine on source"

    @patch.object(_rebalancer_mod, "get_ssh_private_key_path", return_value=SSH_KEY)
    @patch.object(_rebalancer_mod, "log")
    def test_success_does_not_undefine_if_not_running(self, mock_log, mock_key):
        """If VM is not confirmed running on dest, rollback instead of undefine."""
        rb = _make_rebalancer()

        ssh_calls = []

        def fake_run_ssh(host, command, key, timeout=30, capture_output=False):
            ssh_calls.append((host, command))
            if "virsh shutdown" in command:
                return _ok()
            if "virsh domstate" in command and host == SOURCE:
                return _ok(stdout="shut off")
            if "virsh dumpxml" in command:
                return _ok(stdout="<domain>...</domain>")
            if "virsh define" in command:
                return _ok()
            if "virsh start" in command:
                return _ok()
            return _disk_verify_response(command) or _ok()

        def fake_run_scp(src_host, src_path, dst_host, dst_path, key, timeout=300, **kwargs):
            return _ok()

        def fake_is_vm_running(host, vm_name, key):
            return False  # VM not running on destination

        rb._run_ssh = fake_run_ssh
        rb._run_scp = fake_run_scp
        rb._is_vm_running = fake_is_vm_running

        with patch("time.sleep"):
            result = rb.migrate_vm(VM_NAME, SOURCE, DEST)

        assert result is False

        # Verify undefine on source did NOT happen
        undefine_source = [
            (h, c) for h, c in ssh_calls
            if h == SOURCE and f"virsh undefine {VM_NAME}" in c
        ]
        assert len(undefine_source) == 0, "Should NOT undefine source when VM not running on dest"

        # Verify rollback happened instead (restart on source)
        restart_calls = [
            (h, c) for h, c in ssh_calls
            if h == SOURCE and f"virsh start {VM_NAME}" in c
        ]
        assert len(restart_calls) >= 1, "Expected rollback to restart VM on source"
