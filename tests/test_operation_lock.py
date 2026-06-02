"""
Unit tests for OperationLock.

Validates: Requirements 4.1, 4.2, 4.3, 4.4, 4.5
"""

import importlib.util
import os
import sys
import threading
import time

import pytest

# Add vcontroller to sys.path so internal imports resolve
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))

_mod_path = os.path.join(
    os.path.dirname(__file__), "..", "vcontroller", "src", "operation_lock.py"
)
_spec = importlib.util.spec_from_file_location("vc_operation_lock", _mod_path)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
OperationLock = _mod.OperationLock


class TestOperationLockAcquireRelease:
    """Basic acquire / release behaviour."""

    def test_acquire_when_free(self):
        """Acquiring a free lock succeeds. (Req 4.1)"""
        lock = OperationLock()
        assert lock.acquire("op-1", "10.0.0.1") is True

    def test_acquire_rejects_when_held(self):
        """Acquiring while held returns False. (Req 4.2)"""
        lock = OperationLock()
        lock.acquire("op-1", "10.0.0.1")
        assert lock.acquire("op-2", "10.0.0.2") is False

    def test_acquire_same_id_rejects_when_held(self):
        """Re-acquiring the same operation_id while held returns False."""
        lock = OperationLock()
        lock.acquire("op-1", "10.0.0.1")
        assert lock.acquire("op-1", "10.0.0.1") is False

    def test_release_succeeds(self):
        """Releasing a held lock succeeds. (Req 4.3)"""
        lock = OperationLock()
        lock.acquire("op-1", "10.0.0.1")
        assert lock.release("op-1") is True

    def test_release_wrong_id_fails(self):
        """Releasing with wrong operation_id returns False."""
        lock = OperationLock()
        lock.acquire("op-1", "10.0.0.1")
        assert lock.release("op-wrong") is False

    def test_release_when_free_fails(self):
        """Releasing when no lock is held returns False."""
        lock = OperationLock()
        assert lock.release("op-1") is False

    def test_acquire_after_release(self):
        """Lock can be re-acquired after release. (Req 4.1, 4.3)"""
        lock = OperationLock()
        lock.acquire("op-1", "10.0.0.1")
        lock.release("op-1")
        assert lock.acquire("op-2", "10.0.0.2") is True


class TestOperationLockTimeout:
    """Auto-release on timeout. (Req 4.4)"""

    def test_auto_release_on_timeout(self):
        """Expired lock is auto-released on next acquire attempt."""
        lock = OperationLock(default_timeout=0.1)
        lock.acquire("op-1", "10.0.0.1")
        time.sleep(0.15)
        # Next acquire should succeed because the old lock expired
        assert lock.acquire("op-2", "10.0.0.2") is True

    def test_not_expired_rejects(self):
        """Lock within timeout still rejects new acquire."""
        lock = OperationLock(default_timeout=10.0)
        lock.acquire("op-1", "10.0.0.1")
        assert lock.acquire("op-2", "10.0.0.2") is False

    def test_custom_timeout_per_acquire(self):
        """Per-acquire timeout overrides default."""
        lock = OperationLock(default_timeout=10.0)
        lock.acquire("op-1", "10.0.0.1", timeout=0.1)
        time.sleep(0.15)
        assert lock.acquire("op-2", "10.0.0.2") is True


class TestOperationLockGetLocks:
    """get_locks() introspection."""

    def test_empty_when_free(self):
        """Returns empty dict when no lock held."""
        lock = OperationLock()
        assert lock.get_locks() == {}

    def test_returns_current_lock(self):
        """Returns dict with current lock info."""
        lock = OperationLock()
        lock.acquire("op-1", "10.0.0.1", timeout=60.0)
        locks = lock.get_locks()
        assert "op-1" in locks
        assert locks["op-1"]["node_ip"] == "10.0.0.1"
        assert locks["op-1"]["timeout"] == 60.0
        assert "acquired_at" in locks["op-1"]

    def test_empty_after_release(self):
        """Returns empty dict after lock is released."""
        lock = OperationLock()
        lock.acquire("op-1", "10.0.0.1")
        lock.release("op-1")
        assert lock.get_locks() == {}


class TestOperationLockThreadSafety:
    """Thread-safety. (Req 4.5 — local to process, thread-safe)"""

    def test_concurrent_acquires_only_one_wins(self):
        """Only one of many concurrent acquires should succeed."""
        lock = OperationLock()
        results = []
        barrier = threading.Barrier(10)

        def try_acquire(op_id):
            barrier.wait()
            result = lock.acquire(op_id, "10.0.0.1")
            results.append(result)

        threads = [
            threading.Thread(target=try_acquire, args=(f"op-{i}",))
            for i in range(10)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert results.count(True) == 1
        assert results.count(False) == 9
