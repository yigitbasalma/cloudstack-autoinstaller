"""Unit tests for ElectionManager.start_election() and state property.

Validates: Requirements 6.1, 3.2, 6.5
"""

import threading
import time

from vcontroller.src.election_manager import ElectionManager, ElectionState


def _make_manager(**kwargs):
    """Create an ElectionManager with sensible defaults for testing."""
    defaults = {
        "local_ip": "192.168.1.10",
        "cluster_name": "test-cluster",
        "election_port": 5555,
        "election_period": 30.0,
    }
    defaults.update(kwargs)
    return ElectionManager(**defaults)


class TestStateProperty:
    """Tests for the thread-safe state property."""

    def test_initial_state_is_idle(self):
        em = _make_manager()
        assert em.state == ElectionState.IDLE

    def test_state_returns_electing_after_start(self):
        em = _make_manager(election_period=0.1)
        em._election_loop = lambda: time.sleep(0.5)  # stub to keep thread alive
        em.start_election()
        assert em.state == ElectionState.ELECTING


class TestStartElection:
    """Tests for start_election method."""

    def test_returns_true_on_first_call(self):
        em = _make_manager()
        em._election_loop = lambda: time.sleep(0.5)
        result = em.start_election()
        assert result is True

    def test_sets_state_to_electing(self):
        em = _make_manager()
        em._election_loop = lambda: time.sleep(0.5)
        em.start_election()
        assert em.state == ElectionState.ELECTING

    def test_returns_false_when_already_electing(self):
        """Requirement 6.1: concurrent election prevention."""
        em = _make_manager()
        em._election_loop = lambda: time.sleep(1.0)
        em.start_election()
        result = em.start_election()
        assert result is False

    def test_adds_local_ip_to_candidates(self):
        """Requirement 3.2: own IP must be in candidate set."""
        em = _make_manager(local_ip="10.0.0.1")
        em._election_loop = lambda: time.sleep(0.5)
        em.start_election()
        assert "10.0.0.1" in em._candidates

    def test_clears_previous_candidates(self):
        em = _make_manager(local_ip="10.0.0.1")
        em._candidates.add("10.0.0.99")
        em._election_loop = lambda: time.sleep(0.5)
        em.start_election()
        assert em._candidates == {"10.0.0.1"}

    def test_starts_daemon_thread(self):
        em = _make_manager()
        em._election_loop = lambda: time.sleep(0.5)
        em.start_election()
        assert em._election_thread is not None
        assert em._election_thread.is_alive()
        assert em._election_thread.daemon is True

    def test_clears_cancelled_event(self):
        em = _make_manager()
        em._cancelled.set()
        em._election_loop = lambda: time.sleep(0.5)
        em.start_election()
        assert not em._cancelled.is_set()

    def test_concurrent_start_only_one_succeeds(self):
        """Requirement 6.1: at most one election active at any time."""
        em = _make_manager()
        em._election_loop = lambda: time.sleep(1.0)

        results = []
        barrier = threading.Barrier(10)

        def try_start():
            barrier.wait()
            results.append(em.start_election())

        threads = [threading.Thread(target=try_start) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)

        assert results.count(True) == 1
        assert results.count(False) == 9
