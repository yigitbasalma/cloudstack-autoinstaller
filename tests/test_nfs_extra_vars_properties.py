# Feature: nfs-storage-backend, Property 4: Ansible extra_vars include NFS configuration
"""
Property-based test: Ansible extra_vars include NFS configuration.

For any config with storage_backend == "nfs" and a valid nfs_server_ip, the
extra_vars dictionaries passed to both the management playbook
(configure_management_servers) and the hypervisor agent playbook
(deploy_local_hypervisor_agent) should contain storage_backend: "nfs" and
nfs_server_ip matching the config value.

**Validates: Requirements 5.1, 5.2, 5.3, 4.3**
"""

import sys
import os
import importlib
import importlib.util
from unittest.mock import MagicMock, patch, call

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

import src.ansible_manager as _am_mod
import src.credentials as _creds_mod
from src.ansible_manager import AnsibleManager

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


# ---------------------------------------------------------------------------
# Property 4 — configure_management_servers extra_vars contain NFS config
# ---------------------------------------------------------------------------

@settings(max_examples=100)
@given(nfs_server_ip=ipv4_strategy)
def test_configure_management_servers_extra_vars_contain_nfs_config(nfs_server_ip):
    """
    Property 4 (management playbook): For any config with storage_backend == 'nfs'
    and a valid nfs_server_ip, the extra_vars passed to run_playbook contain
    storage_backend='nfs' and the correct nfs_server_ip.

    **Validates: Requirements 5.1, 5.3**
    """
    config = {
        "storage_backend": "nfs",
        "nfs_server_ip": nfs_server_ip,
        "host_ip": "192.168.1.10",
        "db_mode": "auto",
    }

    am = AnsibleManager.__new__(AnsibleManager)
    am.playbook_dir = "/tmp/test-playbooks"
    am.inventory_path = "/tmp/test-playbooks/inventory.ini"

    captured_extra_vars = {}

    def capture_run_playbook(playbook_name, extra_vars=None):
        captured_extra_vars.update(extra_vars or {})
        return True

    am.run_playbook = capture_run_playbook

    with patch.object(_am_mod, "get_mysql_credentials", return_value={
        "root_password": "root_pass",
        "cloud_password": "cloud_pass",
    }), patch.object(_am_mod, "resolve_mysql_ip", return_value="10.0.0.1"):
        am.configure_management_servers(config)

    assert captured_extra_vars.get("storage_backend") == "nfs"
    assert captured_extra_vars.get("nfs_server_ip") == nfs_server_ip
    assert captured_extra_vars.get("nfs_primary_path") == "/export/primary"
    assert captured_extra_vars.get("nfs_secondary_path") == "/export/secondary"
    assert captured_extra_vars.get("nfs_system_reserved_path") == "/export/system_reserved"


# ---------------------------------------------------------------------------
# Property 4 — deploy_local_hypervisor_agent extra_vars contain NFS config
# ---------------------------------------------------------------------------

@settings(max_examples=100)
@given(nfs_server_ip=ipv4_strategy)
def test_deploy_local_hypervisor_agent_extra_vars_contain_nfs_config(nfs_server_ip):
    """
    Property 4 (hypervisor agent): For any config with storage_backend == 'nfs'
    and a valid nfs_server_ip, the extra_vars passed to
    run_playbook_with_inventory contain storage_backend='nfs' and the correct
    nfs_server_ip.

    **Validates: Requirements 5.2, 5.3**
    """
    vc = _make_vcontroller()

    config = {
        "mode": "create",
        "storage_backend": "nfs",
        "nfs_server_ip": nfs_server_ip,
        "host_ip": "192.168.1.10/24",
        "mgmt_ip": "192.168.1.10",
    }

    captured_extra_vars = {}

    def capture_run_playbook_with_inventory(playbook_name, inventory_path, extra_vars=None):
        captured_extra_vars.update(extra_vars or {})
        return True

    vc.ansible_manager.run_playbook_with_inventory = capture_run_playbook_with_inventory
    # Mock playbook_dir to a temp-safe path so inventory file write succeeds
    vc.ansible_manager.playbook_dir = "/tmp/test-playbooks"

    with patch.dict(sys.modules, {"src.credentials": _creds_mod}), \
         patch.object(_creds_mod, "get_or_create_host_credentials", return_value={
        "password": "test_pass",
        "ssh_public_key": "ssh-rsa AAAA...",
    }), patch("os.makedirs"), \
         patch("builtins.open", MagicMock()), \
         patch("os.remove"):
        result = vc.deploy_local_hypervisor_agent(config)

    assert result is True
    assert captured_extra_vars.get("storage_backend") == "nfs"
    assert captured_extra_vars.get("nfs_server_ip") == nfs_server_ip
