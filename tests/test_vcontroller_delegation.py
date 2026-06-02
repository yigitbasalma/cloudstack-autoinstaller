"""
Unit tests for VController delegation.

Validates that VController correctly instantiates delegate classes
(Requirement 1.5) and orchestrates workflow by calling delegate methods
in the correct order (Requirement 1.6).
"""

import sys
import os
import importlib
import importlib.util
from unittest.mock import MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# Stub system-level dependencies that are unavailable in the test environment
# ---------------------------------------------------------------------------
for _mod in ("libvirt", "watchdog", "watchdog.observers", "watchdog.events", "psutil"):
    if _mod not in sys.modules:
        sys.modules[_mod] = MagicMock()

# Ensure the vcontroller package is importable
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'vcontroller'))
for _k in list(sys.modules.keys()):
    if _k.startswith("src.") or _k == "src":
        sys.modules.pop(_k, None)

from src.network_setup import NetworkSetup
from src.vm_lifecycle import VMLifecycle
from src.ceph_joiner import CephJoiner
from src.node_event_handler import NodeEventHandler

# ---------------------------------------------------------------------------
# Direct file-based import of vcontroller/main.py to avoid namespace conflict
# with tui/main.py when both are on sys.path during full test suite runs.
# Reuse the module if already loaded to avoid stale references when multiple
# test files share the same sys.modules["vc_main"] key.
# ---------------------------------------------------------------------------
# Direct file-based import of vcontroller/main.py to avoid namespace conflict
# with tui/main.py when both are on sys.path during full test suite runs.
# Reuse the module if already loaded to avoid stale references when multiple
# test files share the same sys.modules["vc_main"] key.
# ---------------------------------------------------------------------------
if "vc_main" in sys.modules:
    _vc_main = sys.modules["vc_main"]
else:
    _vc_main_path = os.path.join(
        os.path.dirname(__file__), "..", "vcontroller", "main.py"
    )
    _spec = importlib.util.spec_from_file_location("vc_main", _vc_main_path)
    _vc_main = importlib.util.module_from_spec(_spec)
    # Register under a unique name so patch() can find it
    sys.modules["vc_main"] = _vc_main
    _spec.loader.exec_module(_vc_main)

VController = _vc_main.VController
_PATCH_PREFIX = "vc_main"


# ---------------------------------------------------------------------------
# Helper: create a VController with all heavy dependencies mocked
# ---------------------------------------------------------------------------

def _make_vcontroller():
    """Instantiate VController with system dependencies mocked out."""
    _default_config = {"host_ip": "192.168.1.10/24"}
    with patch(f"{_PATCH_PREFIX}.setup_logging"), \
         patch(f"{_PATCH_PREFIX}.load_config", return_value=_default_config), \
         patch(f"{_PATCH_PREFIX}.VMProvisioner"), \
         patch(f"{_PATCH_PREFIX}.AnsibleManager"), \
         patch(f"{_PATCH_PREFIX}.VMRebalancer"), \
         patch(f"{_PATCH_PREFIX}.CephManager"), \
         patch(f"{_PATCH_PREFIX}.NodeDiscovery"):

        vc = VController()
    return vc


# ---------------------------------------------------------------------------
# Test: delegate attributes after init (Requirement 1.5)
# ---------------------------------------------------------------------------

class TestVControllerInit:
    def test_has_network_setup_attribute(self):
        vc = _make_vcontroller()
        assert type(vc.network_setup).__name__ == "NetworkSetup"

    def test_has_vm_lifecycle_attribute(self):
        vc = _make_vcontroller()
        assert type(vc.vm_lifecycle).__name__ == "VMLifecycle"

    def test_has_ceph_joiner_attribute(self):
        vc = _make_vcontroller()
        assert type(vc.ceph_joiner).__name__ == "CephJoiner"

    def test_node_event_handler_none_before_coordinator(self):
        """node_event_handler is None until the cluster coordinator is initialised."""
        vc = _make_vcontroller()
        assert vc.node_event_handler is None


# ---------------------------------------------------------------------------
# Test: handle_config_change delegates in correct order (Requirement 1.6)
# ---------------------------------------------------------------------------

class TestHandleConfigChangeCreateMode:
    """Verify delegation order in 'create' mode."""

    def _run_create_mode(self):
        """Set up VController and invoke handle_config_change in create mode."""
        vc = _make_vcontroller()

        # Replace delegates with mocks
        vc.network_setup = MagicMock(spec=NetworkSetup)
        vc.vm_lifecycle = MagicMock(spec=VMLifecycle)
        vc.ceph_joiner = MagicMock(spec=CephJoiner)

        vc.network_setup.configure.return_value = True
        vc.ceph_joiner.deploy_ceph.return_value = True
        # Mock the hypervisor agent deployment (not a delegate, still on VController)
        vc.deploy_local_hypervisor_agent = MagicMock(return_value=True)

        config = {"mode": "create", "host_ip": "192.168.1.10/24"}
        state = {}

        with patch(f"{_PATCH_PREFIX}.load_config", return_value=config), \
             patch(f"{_PATCH_PREFIX}.load_state", return_value=state), \
             patch(f"{_PATCH_PREFIX}.save_state"), \
             patch(f"{_PATCH_PREFIX}.save_config"), \
             patch(f"{_PATCH_PREFIX}.ClusterAPI"), \
             patch(f"{_PATCH_PREFIX}.ClusterCoordinator"), \
             patch(f"{_PATCH_PREFIX}.setup_system_reserved_storage", return_value=True), \
             patch(f"{_PATCH_PREFIX}.time") as mock_time:
            mock_time.sleep = MagicMock()
            vc.handle_config_change()

        return vc

    def test_network_setup_called(self):
        vc = self._run_create_mode()
        vc.network_setup.configure.assert_called_once()

    def test_ceph_deploy_called(self):
        vc = self._run_create_mode()
        vc.ceph_joiner.deploy_ceph.assert_called_once()

    def test_vm_lifecycle_provision_called(self):
        vc = self._run_create_mode()
        vc.vm_lifecycle.provision_vms.assert_called_once()

    def test_delegation_order_network_before_ceph_before_vms(self):
        """Network → Ceph → VM provisioning (create mode order)."""
        vc = _make_vcontroller()

        call_order = []

        net_mock = MagicMock(spec=NetworkSetup)
        net_mock.configure.side_effect = lambda *a, **kw: (call_order.append("network"), True)[1]

        ceph_mock = MagicMock(spec=CephJoiner)
        ceph_mock.deploy_ceph.side_effect = lambda *a, **kw: (call_order.append("ceph"), True)[1]

        vm_mock = MagicMock(spec=VMLifecycle)
        vm_mock.provision_vms.side_effect = lambda *a, **kw: call_order.append("vms")

        vc.network_setup = net_mock
        vc.ceph_joiner = ceph_mock
        vc.vm_lifecycle = vm_mock
        # Mock the hypervisor agent deployment (not a delegate)
        vc.deploy_local_hypervisor_agent = MagicMock(return_value=True)

        config = {"mode": "create", "host_ip": "192.168.1.10/24"}
        state = {}

        with patch(f"{_PATCH_PREFIX}.load_config", return_value=config), \
             patch(f"{_PATCH_PREFIX}.load_state", return_value=state), \
             patch(f"{_PATCH_PREFIX}.save_state"), \
             patch(f"{_PATCH_PREFIX}.save_config"), \
             patch(f"{_PATCH_PREFIX}.ClusterAPI"), \
             patch(f"{_PATCH_PREFIX}.ClusterCoordinator"), \
             patch(f"{_PATCH_PREFIX}.setup_system_reserved_storage", return_value=True), \
             patch(f"{_PATCH_PREFIX}.time") as mock_time:
            mock_time.sleep = MagicMock()
            vc.handle_config_change()

        assert call_order == ["network", "ceph", "vms"]


# ---------------------------------------------------------------------------
# Test: on_node_added / on_node_removed delegate to NodeEventHandler
# ---------------------------------------------------------------------------

class TestNodeEventDelegation:
    def _make_vc_with_handler(self):
        vc = _make_vcontroller()
        vc.node_event_handler = MagicMock(spec=NodeEventHandler)
        vc.coordinator_initialized = True
        return vc

    def test_on_node_added_delegates(self):
        vc = self._make_vc_with_handler()
        node_info = {"ip": "192.168.1.50", "hostname": "node-50"}
        vc.on_node_added(node_info)
        vc.node_event_handler.on_node_added.assert_called_once_with(
            node_info, vc.local_ip
        )

    def test_on_node_removed_delegates(self):
        vc = self._make_vc_with_handler()
        node_info = {"ip": "192.168.1.50", "hostname": "node-50"}
        vc.on_node_removed(node_info)
        vc.node_event_handler.on_node_removed.assert_called_once_with(
            node_info, vc.local_ip
        )

    def test_on_node_removed_no_error_when_handler_not_initialized(self):
        vc = _make_vcontroller()
        assert vc.node_event_handler is None
        # Should not raise — just logs a warning
        vc.on_node_removed({"ip": "192.168.1.50"})
