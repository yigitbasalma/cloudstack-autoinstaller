"""
Unit tests for VMPlacementRegistry.

Validates: Requirements 3.1, 3.2, 3.3, 3.4, 3.5
"""

import importlib.util
import json
import os
import sys
import threading

import pytest

# Add vcontroller to sys.path so internal imports resolve
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))

_mod_path = os.path.join(
    os.path.dirname(__file__), "..", "vcontroller", "src", "vm_placement_registry.py"
)
_spec = importlib.util.spec_from_file_location("vc_vm_placement_registry", _mod_path)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
VMPlacementRegistry = _mod.VMPlacementRegistry


@pytest.fixture
def tmp_placement_file(tmp_path):
    """Return a path to a temporary placement file."""
    return str(tmp_path / "vm-placement.json")


class TestRecordAndGetPlacements:
    """record_placement / get_all_placements behaviour. (Req 3.1, 3.2, 3.3)"""

    def test_record_single_placement(self, tmp_placement_file):
        """Recording a placement makes it retrievable."""
        reg = VMPlacementRegistry(tmp_placement_file)
        reg.record_placement("mgmt-1", "management", "10.0.0.1")
        placements = reg.get_all_placements()
        assert len(placements) == 1
        assert placements[0] == {"vm_name": "mgmt-1", "role": "management", "host_ip": "10.0.0.1"}

    def test_record_multiple_placements(self, tmp_placement_file):
        """Multiple placements are all retrievable."""
        reg = VMPlacementRegistry(tmp_placement_file)
        reg.record_placement("mgmt-1", "management", "10.0.0.1")
        reg.record_placement("mysql-1", "mysql", "10.0.0.2")
        reg.record_placement("haproxy-1", "haproxy", "10.0.0.3")
        placements = reg.get_all_placements()
        assert len(placements) == 3
        names = {p["vm_name"] for p in placements}
        assert names == {"mgmt-1", "mysql-1", "haproxy-1"}

    def test_record_overwrites_existing(self, tmp_placement_file):
        """Recording the same vm_name overwrites the previous entry."""
        reg = VMPlacementRegistry(tmp_placement_file)
        reg.record_placement("mgmt-1", "management", "10.0.0.1")
        reg.record_placement("mgmt-1", "management", "10.0.0.99")
        placements = reg.get_all_placements()
        assert len(placements) == 1
        assert placements[0]["host_ip"] == "10.0.0.99"

    def test_get_all_placements_empty(self, tmp_placement_file):
        """Empty registry returns empty list."""
        reg = VMPlacementRegistry(tmp_placement_file)
        assert reg.get_all_placements() == []

    def test_record_persists_to_disk(self, tmp_placement_file):
        """record_placement persists data to the JSON file. (Req 3.2)"""
        reg = VMPlacementRegistry(tmp_placement_file)
        reg.record_placement("mgmt-1", "management", "10.0.0.1")
        assert os.path.exists(tmp_placement_file)
        with open(tmp_placement_file) as f:
            data = json.load(f)
        assert "mgmt-1" in data["placements"]


class TestRemovePlacement:
    """remove_placement behaviour. (Req 3.5)"""

    def test_remove_existing_returns_true(self, tmp_placement_file):
        """Removing a present entry returns True."""
        reg = VMPlacementRegistry(tmp_placement_file)
        reg.record_placement("mgmt-1", "management", "10.0.0.1")
        assert reg.remove_placement("mgmt-1") is True
        assert reg.get_all_placements() == []

    def test_remove_nonexistent_returns_false(self, tmp_placement_file):
        """Removing a non-existent entry returns False."""
        reg = VMPlacementRegistry(tmp_placement_file)
        assert reg.remove_placement("no-such-vm") is False

    def test_remove_persists_to_disk(self, tmp_placement_file):
        """remove_placement updates the persisted file. (Req 3.5)"""
        reg = VMPlacementRegistry(tmp_placement_file)
        reg.record_placement("mgmt-1", "management", "10.0.0.1")
        reg.record_placement("mysql-1", "mysql", "10.0.0.2")
        reg.remove_placement("mgmt-1")
        with open(tmp_placement_file) as f:
            data = json.load(f)
        assert "mgmt-1" not in data["placements"]
        assert "mysql-1" in data["placements"]

    def test_remove_then_get(self, tmp_placement_file):
        """After removal, get_all_placements no longer includes the entry."""
        reg = VMPlacementRegistry(tmp_placement_file)
        reg.record_placement("mgmt-1", "management", "10.0.0.1")
        reg.record_placement("mysql-1", "mysql", "10.0.0.2")
        reg.remove_placement("mgmt-1")
        names = {p["vm_name"] for p in reg.get_all_placements()}
        assert names == {"mysql-1"}


class TestLoadPersistence:
    """Load / persist round-trip and error handling. (Req 3.3, 3.4)"""

    def test_load_restores_entries(self, tmp_placement_file):
        """Loading from a persisted file restores entries. (Req 3.3)"""
        reg1 = VMPlacementRegistry(tmp_placement_file)
        reg1.record_placement("mgmt-1", "management", "10.0.0.1")
        reg1.record_placement("mysql-1", "mysql", "10.0.0.2")

        reg2 = VMPlacementRegistry(tmp_placement_file)
        placements = reg2.get_all_placements()
        assert len(placements) == 2
        names = {p["vm_name"] for p in placements}
        assert names == {"mgmt-1", "mysql-1"}

    def test_missing_file_starts_empty(self, tmp_placement_file):
        """Missing file results in empty registry, no crash. (Req 3.4)"""
        reg = VMPlacementRegistry(tmp_placement_file)
        assert reg.get_all_placements() == []

    def test_missing_file_logs_warning(self, tmp_placement_file, caplog):
        """Missing file logs a warning. (Req 3.4)"""
        import logging
        with caplog.at_level(logging.WARNING):
            VMPlacementRegistry(tmp_placement_file)
        assert "file not found" in caplog.text.lower() or "starting empty" in caplog.text.lower()

    def test_corrupt_file_starts_empty(self, tmp_placement_file):
        """Corrupt JSON file results in empty registry, no crash. (Req 3.4)"""
        with open(tmp_placement_file, "w") as f:
            f.write("not valid json {{{")
        reg = VMPlacementRegistry(tmp_placement_file)
        assert reg.get_all_placements() == []

    def test_corrupt_file_logs_warning(self, tmp_placement_file, caplog):
        """Corrupt file logs a warning. (Req 3.4)"""
        import logging
        with open(tmp_placement_file, "w") as f:
            f.write("{{{bad json")
        with caplog.at_level(logging.WARNING):
            VMPlacementRegistry(tmp_placement_file)
        assert "starting empty" in caplog.text.lower() or "failed to load" in caplog.text.lower()

    def test_empty_file_starts_empty(self, tmp_placement_file):
        """Empty file results in empty registry, no crash. (Req 3.4)"""
        with open(tmp_placement_file, "w") as f:
            f.write("")
        reg = VMPlacementRegistry(tmp_placement_file)
        assert reg.get_all_placements() == []

    def test_persist_creates_parent_dirs(self, tmp_path):
        """persist() creates parent directories if needed."""
        deep_path = str(tmp_path / "a" / "b" / "vm-placement.json")
        reg = VMPlacementRegistry(deep_path)
        reg.record_placement("mgmt-1", "management", "10.0.0.1")
        assert os.path.exists(deep_path)


class TestConcurrentAccess:
    """Thread-safety of concurrent operations."""

    def test_concurrent_record_placements(self, tmp_placement_file):
        """Concurrent records from multiple threads produce correct count."""
        reg = VMPlacementRegistry(tmp_placement_file)
        barrier = threading.Barrier(10)

        def record(i):
            barrier.wait()
            reg.record_placement(f"vm-{i}", "management", f"10.0.0.{i}")

        threads = [threading.Thread(target=record, args=(i,)) for i in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert len(reg.get_all_placements()) == 10

    def test_concurrent_record_same_vm(self, tmp_placement_file):
        """Concurrent records of the same vm_name — final state has one entry."""
        reg = VMPlacementRegistry(tmp_placement_file)
        barrier = threading.Barrier(10)

        def record(i):
            barrier.wait()
            reg.record_placement("mgmt-1", "management", f"10.0.0.{i}")

        threads = [threading.Thread(target=record, args=(i,)) for i in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        placements = reg.get_all_placements()
        assert len(placements) == 1
        assert placements[0]["vm_name"] == "mgmt-1"

    def test_concurrent_record_and_remove(self, tmp_placement_file):
        """Concurrent records and removes don't crash or corrupt state."""
        reg = VMPlacementRegistry(tmp_placement_file)
        # Pre-populate some entries
        for i in range(5):
            reg.record_placement(f"vm-{i}", "management", f"10.0.0.{i}")

        barrier = threading.Barrier(10)

        def record(i):
            barrier.wait()
            reg.record_placement(f"vm-new-{i}", "mysql", f"10.0.1.{i}")

        def remove(i):
            barrier.wait()
            reg.remove_placement(f"vm-{i}")

        threads = []
        for i in range(5):
            threads.append(threading.Thread(target=record, args=(i,)))
            threads.append(threading.Thread(target=remove, args=(i,)))

        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # All new entries should be present, all old entries should be removed
        placements = reg.get_all_placements()
        names = {p["vm_name"] for p in placements}
        for i in range(5):
            assert f"vm-new-{i}" in names
            assert f"vm-{i}" not in names
