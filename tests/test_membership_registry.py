"""
Unit tests for MembershipRegistry.

Validates: Requirements 3.1, 3.2, 3.3, 3.4
"""

import importlib.util
import json
import os
import sys
import threading
import tempfile

import pytest

# Add vcontroller to sys.path so internal imports resolve
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))

_mod_path = os.path.join(
    os.path.dirname(__file__), "..", "vcontroller", "src", "membership_registry.py"
)
_spec = importlib.util.spec_from_file_location("vc_membership_registry", _mod_path)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
MembershipRegistry = _mod.MembershipRegistry


@pytest.fixture
def tmp_membership_file(tmp_path):
    """Return a path to a temporary membership file."""
    return str(tmp_path / "members.json")


class TestMembershipRegistryAddRemove:
    """add_node / remove_node / get_active_nodes behaviour."""

    def test_add_node_returns_true(self, tmp_membership_file):
        """Adding a new node returns True. (Req 3.1)"""
        reg = MembershipRegistry(tmp_membership_file)
        assert reg.add_node("10.0.0.1") is True

    def test_add_duplicate_returns_false(self, tmp_membership_file):
        """Adding an already-present node returns False."""
        reg = MembershipRegistry(tmp_membership_file)
        reg.add_node("10.0.0.1")
        assert reg.add_node("10.0.0.1") is False

    def test_remove_node_returns_true(self, tmp_membership_file):
        """Removing a present node returns True. (Req 3.2)"""
        reg = MembershipRegistry(tmp_membership_file)
        reg.add_node("10.0.0.1")
        assert reg.remove_node("10.0.0.1") is True

    def test_remove_absent_returns_false(self, tmp_membership_file):
        """Removing a node not in the set returns False."""
        reg = MembershipRegistry(tmp_membership_file)
        assert reg.remove_node("10.0.0.99") is False

    def test_get_active_nodes_empty(self, tmp_membership_file):
        """Empty registry returns empty set. (Req 3.3)"""
        reg = MembershipRegistry(tmp_membership_file)
        assert reg.get_active_nodes() == set()

    def test_get_active_nodes_after_adds(self, tmp_membership_file):
        """get_active_nodes reflects added nodes. (Req 3.3)"""
        reg = MembershipRegistry(tmp_membership_file)
        reg.add_node("10.0.0.1")
        reg.add_node("10.0.0.2")
        assert reg.get_active_nodes() == {"10.0.0.1", "10.0.0.2"}

    def test_get_active_nodes_after_remove(self, tmp_membership_file):
        """get_active_nodes reflects removed nodes. (Req 3.2, 3.3)"""
        reg = MembershipRegistry(tmp_membership_file)
        reg.add_node("10.0.0.1")
        reg.add_node("10.0.0.2")
        reg.remove_node("10.0.0.1")
        assert reg.get_active_nodes() == {"10.0.0.2"}

    def test_get_active_nodes_returns_copy(self, tmp_membership_file):
        """Returned set is a copy — mutating it doesn't affect registry."""
        reg = MembershipRegistry(tmp_membership_file)
        reg.add_node("10.0.0.1")
        nodes = reg.get_active_nodes()
        nodes.add("10.0.0.99")
        assert reg.get_active_nodes() == {"10.0.0.1"}


class TestMembershipRegistryPersistence:
    """Persist / load round-trip. (Req 3.4)"""

    def test_persist_creates_file(self, tmp_membership_file):
        """persist() writes a JSON file to disk."""
        reg = MembershipRegistry(tmp_membership_file)
        reg.add_node("10.0.0.1")
        assert os.path.exists(tmp_membership_file)

    def test_persist_file_format(self, tmp_membership_file):
        """Persisted file has expected JSON structure."""
        reg = MembershipRegistry(tmp_membership_file)
        reg.add_node("10.0.0.1")
        reg.add_node("10.0.0.2")
        with open(tmp_membership_file) as f:
            data = json.load(f)
        assert "nodes" in data
        assert "updated_at" in data
        assert sorted(data["nodes"]) == ["10.0.0.1", "10.0.0.2"]

    def test_load_restores_nodes(self, tmp_membership_file):
        """Loading from a persisted file restores the node set. (Req 3.4)"""
        reg1 = MembershipRegistry(tmp_membership_file)
        reg1.add_node("10.0.0.1")
        reg1.add_node("10.0.0.2")

        reg2 = MembershipRegistry(tmp_membership_file)
        assert reg2.get_active_nodes() == {"10.0.0.1", "10.0.0.2"}

    def test_load_missing_file_starts_empty(self, tmp_membership_file):
        """Missing file results in empty set, no crash."""
        reg = MembershipRegistry(tmp_membership_file)
        assert reg.get_active_nodes() == set()

    def test_load_corrupt_file_starts_empty(self, tmp_membership_file):
        """Corrupt JSON file results in empty set, no crash."""
        with open(tmp_membership_file, 'w') as f:
            f.write("not valid json {{{")
        reg = MembershipRegistry(tmp_membership_file)
        assert reg.get_active_nodes() == set()

    def test_load_empty_file_starts_empty(self, tmp_membership_file):
        """Empty file results in empty set, no crash."""
        with open(tmp_membership_file, 'w') as f:
            f.write("")
        reg = MembershipRegistry(tmp_membership_file)
        assert reg.get_active_nodes() == set()

    def test_persist_creates_parent_dirs(self, tmp_path):
        """persist() creates parent directories if needed."""
        deep_path = str(tmp_path / "a" / "b" / "members.json")
        reg = MembershipRegistry(deep_path)
        reg.add_node("10.0.0.1")
        assert os.path.exists(deep_path)


class TestMembershipRegistryThreadSafety:
    """Thread-safety of concurrent add/remove operations."""

    def test_concurrent_adds(self, tmp_membership_file):
        """Concurrent adds from multiple threads produce correct set."""
        reg = MembershipRegistry(tmp_membership_file)
        barrier = threading.Barrier(10)

        def add_node(ip):
            barrier.wait()
            reg.add_node(ip)

        threads = [
            threading.Thread(target=add_node, args=(f"10.0.0.{i}",))
            for i in range(10)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert len(reg.get_active_nodes()) == 10

    def test_concurrent_add_same_ip(self, tmp_membership_file):
        """Concurrent adds of the same IP — only one returns True."""
        reg = MembershipRegistry(tmp_membership_file)
        results = []
        barrier = threading.Barrier(10)

        def add_node():
            barrier.wait()
            results.append(reg.add_node("10.0.0.1"))

        threads = [threading.Thread(target=add_node) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert results.count(True) == 1
        assert results.count(False) == 9
        assert reg.get_active_nodes() == {"10.0.0.1"}
