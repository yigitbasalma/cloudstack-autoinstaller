"""Unit tests for ElectionManager._election_loop, _broadcast_message, _receive_messages.

Validates: Requirements 2.1, 2.2, 2.3, 2.4, 3.1, 3.3, 3.4, 3.5, 6.2, 6.5
"""

import socket
import threading
import time
from unittest.mock import MagicMock

from vcontroller.src.election_manager import ElectionManager, ElectionState


def _make_manager(**kwargs):
    """Create an ElectionManager with sensible defaults for testing."""
    defaults = {
        "local_ip": "192.168.1.10",
        "cluster_name": "test-cluster",
        "election_port": 0,  # OS-assigned port to avoid conflicts
        "election_period": 2.0,  # short period for fast tests
    }
    defaults.update(kwargs)
    return ElectionManager(**defaults)


def _find_free_port():
    """Find a free UDP port for testing."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("", 0))
        return s.getsockname()[1]


class TestElectionLoop:
    """Tests for _election_loop method."""

    def test_election_loop_calls_on_election_won_when_local_is_lowest(self):
        """Req 3.1, 3.4: lowest IP wins; single candidate = self."""
        won_callback = MagicMock()
        lost_callback = MagicMock()
        port = _find_free_port()

        em = _make_manager(
            local_ip="10.0.0.1",
            election_period=1.0,
            election_port=port,
            on_election_won=won_callback,
            on_election_lost=lost_callback,
        )
        em.start_election()
        em._election_thread.join(timeout=10)

        won_callback.assert_called_once_with("10.0.0.1")
        lost_callback.assert_not_called()

    def test_election_loop_calls_on_election_lost_when_lower_ip_present(self):
        """Req 3.1: lowest IP wins among candidates."""
        won_callback = MagicMock()
        lost_callback = MagicMock()
        port = _find_free_port()

        em = _make_manager(
            local_ip="192.168.1.100",
            election_period=1.5,
            election_port=port,
            on_election_won=won_callback,
            on_election_lost=lost_callback,
        )

        # Inject a lower IP into candidates before election starts
        em.start_election()
        with em._candidates_lock:
            em._candidates.add("10.0.0.1")

        em._election_thread.join(timeout=10)

        lost_callback.assert_called_once_with("10.0.0.1")
        won_callback.assert_not_called()

    def test_election_loop_transitions_to_idle_after_completion(self):
        """Req 6.1: state returns to IDLE after election."""
        port = _find_free_port()
        em = _make_manager(election_period=1.0, election_port=port)
        em.start_election()
        em._election_thread.join(timeout=10)

        assert em.state == ElectionState.IDLE

    def test_election_loop_passes_through_decided_state(self):
        """State machine: ELECTING → DECIDED → IDLE."""
        port = _find_free_port()
        states_seen = []

        original_won = MagicMock()

        def capture_state_on_won(winner_ip):
            states_seen.append(em.state)
            original_won(winner_ip)

        em = _make_manager(
            election_period=1.0,
            election_port=port,
            on_election_won=capture_state_on_won,
        )
        em.start_election()
        em._election_thread.join(timeout=10)

        # During callback, state should be DECIDED
        assert ElectionState.DECIDED in states_seen
        # After completion, state should be IDLE
        assert em.state == ElectionState.IDLE

    def test_election_loop_cancellation_sets_idle(self):
        """Req 6.4: cancellation resets state to IDLE."""
        port = _find_free_port()
        won_callback = MagicMock()
        lost_callback = MagicMock()

        em = _make_manager(
            election_period=10.0,  # long period
            election_port=port,
            on_election_won=won_callback,
            on_election_lost=lost_callback,
        )
        em.start_election()

        # Cancel after a short delay
        time.sleep(0.3)
        em._cancelled.set()
        em._election_thread.join(timeout=10)

        assert em.state == ElectionState.IDLE
        won_callback.assert_not_called()
        lost_callback.assert_not_called()

    def test_election_loop_socket_error_resets_to_idle(self):
        """Socket errors should reset state to IDLE."""
        port = _find_free_port()

        # Bind the port exclusively (without SO_REUSEADDR) to block it
        blocker = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        blocker.bind(("127.0.0.1", port))

        try:
            em = _make_manager(election_period=1.0, election_port=port)
            # Monkey-patch socket creation to raise OSError
            original_socket = socket.socket

            def failing_socket(*args, **kwargs):
                raise OSError("Simulated socket error")

            socket.socket = failing_socket
            try:
                with em._state_lock:
                    em._state = ElectionState.ELECTING
                em._election_loop()
                assert em.state == ElectionState.IDLE
            finally:
                socket.socket = original_socket
        finally:
            blocker.close()

    def test_election_loop_no_callbacks_when_none(self):
        """Callbacks should be optional (None)."""
        port = _find_free_port()
        em = _make_manager(
            election_period=1.0,
            election_port=port,
            on_election_won=None,
            on_election_lost=None,
        )
        em.start_election()
        em._election_thread.join(timeout=10)
        # Should complete without error
        assert em.state == ElectionState.IDLE


class TestBroadcastMessage:
    """Tests for _broadcast_message method."""

    def test_broadcast_sends_formatted_message(self):
        """Req 2.1: sends cluster_name:election:ip_address format."""
        port = _find_free_port()
        em = _make_manager(
            local_ip="10.0.0.5",
            cluster_name="mycluster",
            election_port=port,
        )

        # Create a receiver socket
        receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        receiver.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        receiver.bind(("", port))
        receiver.settimeout(2.0)

        # Create a sender socket
        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sender.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sender.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

        try:
            em._broadcast_message(sender)
            data, _addr = receiver.recvfrom(1024)
            message = data.decode("utf-8")
            assert message == "mycluster:election:10.0.0.5"
        finally:
            sender.close()
            receiver.close()


class TestReceiveMessages:
    """Tests for _receive_messages method."""

    def test_receive_adds_matching_candidate(self):
        """Req 2.3: messages with matching cluster_name are accepted."""
        port = _find_free_port()
        em = _make_manager(
            cluster_name="testcluster",
            election_port=port,
        )

        # Create receiver socket
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("", port))
        sock.settimeout(1.0)

        # Send a valid message
        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        msg = "testcluster:election:10.0.0.99"
        sender.sendto(msg.encode("utf-8"), ("127.0.0.1", port))

        try:
            em._receive_messages(sock, 2.0)
            with em._candidates_lock:
                assert "10.0.0.99" in em._candidates
        finally:
            sock.close()
            sender.close()

    def test_receive_ignores_different_cluster(self):
        """Req 2.4: messages from different cluster are silently ignored."""
        port = _find_free_port()
        em = _make_manager(
            cluster_name="mycluster",
            election_port=port,
        )

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("", port))
        sock.settimeout(1.0)

        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        msg = "othercluster:election:10.0.0.99"
        sender.sendto(msg.encode("utf-8"), ("127.0.0.1", port))

        try:
            em._receive_messages(sock, 2.0)
            with em._candidates_lock:
                assert "10.0.0.99" not in em._candidates
        finally:
            sock.close()
            sender.close()

    def test_receive_ignores_invalid_message(self):
        """Req 6.3: invalid messages are ignored with warning."""
        port = _find_free_port()
        em = _make_manager(election_port=port)

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("", port))
        sock.settimeout(1.0)

        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        msg = "garbage-data-no-colons"
        sender.sendto(msg.encode("utf-8"), ("127.0.0.1", port))

        try:
            em._receive_messages(sock, 2.0)
            with em._candidates_lock:
                # Only local_ip should be there if previously added
                assert len(em._candidates) == 0
        finally:
            sock.close()
            sender.close()

    def test_receive_handles_timeout_gracefully(self):
        """socket.timeout is normal — no data available."""
        port = _find_free_port()
        em = _make_manager(election_port=port)

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("", port))
        sock.settimeout(0.1)

        try:
            # Should return without error when no data arrives
            em._receive_messages(sock, 0.2)
        finally:
            sock.close()
