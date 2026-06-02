# Feature: nfs-storage-backend, Property 3: Ceph operations skipped when storage_backend is NFS
"""
Property-based test: Ceph operations skipped when storage_backend is NFS.

For any config with storage_backend == "nfs", the VController provisioning flow
should not invoke CephJoiner.deploy_ceph (create mode) or
CephJoiner.join_ceph_cluster (join mode).

**Validates: Requirements 3.1, 3.2, 3.3**
"""

import sys
import os
import importlib
import importlib.util
from unittest.mock import MagicMock, patch

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

# ---------------------------------------------------------------------------
# Stub system-level dependencies unavailable in the test environment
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
# Direct file-based import of vcontroller/main.py (same pattern as
# test_vcontroller_delegation.py). Reuse the module if already loaded to
# avoid stale references when multiple test files share sys.modules["vc_main"].
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Direct file-based import of vcontroller/main.py (same pattern as
# test_vcontroller_delegation.py). Reuse the module if already loaded to
# avoid stale references when multiple test files share sys.modules["vc_main"].
# ---------------------------------------------------------------------------
if "vc_main" in sys.modules:
    _vc_main = sys.modules["vc_main"]
else:
    _vc_main_path = os.path.join(
        os.path.dirname(__file__), "..", "vcontroller", "main.py"
    )
    _spec = importlib.util.spec_from_file_location("vc_main", _vc_main_path)
    _vc_main = importlib.util.module_from_spec(_spec)
    sys.modules["vc_main"] = _vc_main
    _spec.loader.exec_module(_vc_main)

VController = _vc_main.VController
_PATCH_PREFIX = "vc_main"


# ---------------------------------------------------------------------------
# Helper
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
# Hypothesis strategies
# ---------------------------------------------------------------------------

ipv4_strategy = st.tuples(
    st.integers(min_value=1, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=1, max_value=254),
).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}")

cidr_strategy = st.tuples(
    ipv4_strategy,
    st.integers(min_value=8, max_value=30),
).map(lambda t: f"{t[0]}/{t[1]}")


# ---------------------------------------------------------------------------
# Property 3 — Create mode: deploy_ceph never called when NFS
# ---------------------------------------------------------------------------

@settings(max_examples=100)
@given(
    nfs_server_ip=ipv4_strategy,
    host_ip_cidr=cidr_strategy,
)
def test_ceph_deploy_skipped_in_create_mode_when_nfs(nfs_server_ip, host_ip_cidr):
    """
    Property 3 (create mode): For any config with storage_backend == 'nfs',
    CephJoiner.deploy_ceph is never called during create-mode provisioning.

    **Validates: Requirements 3.1, 3.3**
    """
    vc = _make_vcontroller()

    # Replace delegates with mocks
    vc.network_setup = MagicMock(spec=NetworkSetup)
    vc.network_setup.configure.return_value = True
    vc.ceph_joiner = MagicMock(spec=CephJoiner)
    vc.vm_lifecycle = MagicMock(spec=VMLifecycle)
    vc.deploy_local_hypervisor_agent = MagicMock(return_value=True)

    config = {
        "mode": "create",
        "storage_backend": "nfs",
        "nfs_server_ip": nfs_server_ip,
        "host_ip": host_ip_cidr,
    }
    state = {}

    with patch(f"{_PATCH_PREFIX}.load_config", return_value=config), \
         patch(f"{_PATCH_PREFIX}.load_state", return_value=state), \
         patch(f"{_PATCH_PREFIX}.save_state"), \
         patch(f"{_PATCH_PREFIX}.save_config"), \
         patch(f"{_PATCH_PREFIX}.ClusterAPI"), \
         patch(f"{_PATCH_PREFIX}.ClusterCoordinator") as mock_cc, \
         patch(f"{_PATCH_PREFIX}.time") as mock_time, \
         patch(f"{_PATCH_PREFIX}.get_is_master", return_value=True), \
         patch(f"{_PATCH_PREFIX}.HAConfigPoller"), \
         patch(f"{_PATCH_PREFIX}.setup_system_reserved_storage", return_value=True), \
         patch(f"{_PATCH_PREFIX}.NodeEventHandler"):
        mock_time.sleep = MagicMock()
        mock_cc.return_value.wait_for_ready.return_value = True
        vc.handle_config_change()

    # deploy_ceph must never be called
    vc.ceph_joiner.deploy_ceph.assert_not_called()


# ---------------------------------------------------------------------------
# Property 3 — Join mode: join_ceph_cluster never called when NFS
# ---------------------------------------------------------------------------

@settings(max_examples=100)
@given(
    nfs_server_ip=ipv4_strategy,
    host_ip_cidr=cidr_strategy,
)
def test_ceph_join_skipped_in_join_mode_when_nfs(nfs_server_ip, host_ip_cidr):
    """
    Property 3 (join mode): For any config with storage_backend == 'nfs',
    CephJoiner.join_ceph_cluster is never called during join-mode provisioning.

    **Validates: Requirements 3.2, 3.3**
    """
    vc = _make_vcontroller()

    # Replace delegates with mocks
    vc.network_setup = MagicMock(spec=NetworkSetup)
    vc.network_setup.configure.return_value = True
    vc.ceph_joiner = MagicMock(spec=CephJoiner)
    vc.vm_lifecycle = MagicMock(spec=VMLifecycle)
    vc.deploy_local_hypervisor_agent = MagicMock(return_value=True)

    config = {
        "mode": "join",
        "storage_backend": "nfs",
        "nfs_server_ip": nfs_server_ip,
        "host_ip": host_ip_cidr,
        "mgmt_server": "10.0.0.1",
    }
    state = {}

    with patch(f"{_PATCH_PREFIX}.load_config", return_value=config), \
         patch(f"{_PATCH_PREFIX}.load_state", return_value=state), \
         patch(f"{_PATCH_PREFIX}.save_state"), \
         patch(f"{_PATCH_PREFIX}.save_config"), \
         patch(f"{_PATCH_PREFIX}.ClusterAPI"), \
         patch(f"{_PATCH_PREFIX}.ClusterCoordinator") as mock_cc, \
         patch(f"{_PATCH_PREFIX}.time") as mock_time, \
         patch(f"{_PATCH_PREFIX}.get_is_master", return_value=False), \
         patch(f"{_PATCH_PREFIX}.HAConfigPoller"), \
         patch(f"{_PATCH_PREFIX}.setup_system_reserved_storage", return_value=True), \
         patch(f"{_PATCH_PREFIX}.NodeEventHandler"):
        mock_time.sleep = MagicMock()
        mock_cc.return_value.wait_for_ready.return_value = True
        vc.handle_config_change()

    # join_ceph_cluster must never be called
    vc.ceph_joiner.join_ceph_cluster.assert_not_called()
