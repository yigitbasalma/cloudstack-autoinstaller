"""
Local operation lock for cluster-wide operations.

Thread-safe lock with operation ID tracking and configurable auto-release timeout.
Replaces the Raft-replicated operation lock from ClusterState.

Requirements: 4.1, 4.2, 4.3, 4.4, 4.5
"""

import logging
import threading
import time
from typing import Dict, Optional


class OperationLock:
    """Local lock with timeout for cluster-wide operations.

    Only one operation can hold the lock at a time. If a lock is held
    longer than its timeout, it is automatically released when the next
    acquire is attempted (lazy expiration).

    Thread-safe via threading.Lock.
    """

    def __init__(self, default_timeout: float = 300.0):
        """
        Args:
            default_timeout: Default lock timeout in seconds.
        """
        self._default_timeout = default_timeout
        self._lock = threading.Lock()
        # Current lock state (None when no lock held)
        self._current: Optional[Dict] = None

    def acquire(self, operation_id: str, node_ip: str,
                timeout: float = None) -> bool:
        """Acquire the operation lock.

        If a lock is already held but has exceeded its timeout, it is
        auto-released and the new acquire succeeds.

        Args:
            operation_id: Unique identifier for the operation.
            node_ip: IP of the node requesting the lock.
            timeout: Lock timeout in seconds. Uses default if None.

        Returns:
            True if the lock was acquired, False if already held.
        """
        if timeout is None:
            timeout = self._default_timeout

        with self._lock:
            now = time.time()

            if self._current is not None:
                elapsed = now - self._current['acquired_at']
                if elapsed >= self._current['timeout']:
                    # Auto-release expired lock (Req 4.4)
                    logging.error(
                        "Operation lock auto-released after %.1fs: "
                        "operation_id=%s, node_ip=%s",
                        elapsed,
                        self._current['operation_id'],
                        self._current['node_ip'],
                    )
                    self._current = None
                else:
                    # Lock still held (Req 4.2)
                    logging.warning(
                        "Operation lock already held by %s (operation_id=%s), "
                        "rejecting acquire for %s",
                        self._current['node_ip'],
                        self._current['operation_id'],
                        operation_id,
                    )
                    return False

            # Acquire lock (Req 4.1)
            self._current = {
                'operation_id': operation_id,
                'node_ip': node_ip,
                'acquired_at': now,
                'timeout': timeout,
            }
            logging.debug(
                "Operation lock acquired: operation_id=%s, node_ip=%s, timeout=%s",
                operation_id, node_ip, timeout,
            )
            return True

    def release(self, operation_id: str) -> bool:
        """Release the operation lock.

        Args:
            operation_id: The operation ID that holds the lock.

        Returns:
            True if the lock was released, False if not held or wrong ID.
        """
        with self._lock:
            if self._current is None:
                return False
            if self._current['operation_id'] != operation_id:
                return False

            logging.debug(
                "Operation lock released: operation_id=%s", operation_id,
            )
            self._current = None
            return True

    def get_locks(self) -> Dict[str, Dict]:
        """Return current lock info.

        Returns:
            Dict mapping operation_id to lock details, or empty dict if
            no lock is held.
        """
        with self._lock:
            if self._current is None:
                return {}
            return {
                self._current['operation_id']: {
                    'node_ip': self._current['node_ip'],
                    'acquired_at': self._current['acquired_at'],
                    'timeout': self._current['timeout'],
                }
            }
