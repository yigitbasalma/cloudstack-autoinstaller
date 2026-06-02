"""Unit tests for VMLifecycle class (Requirement 1.2)."""

import os
import sys
from unittest.mock import MagicMock, patch, call

import pytest

# Stub out libvirt before importing modules that depend on it
if "libvirt" not in sys.modules:
    sys.modules["libvirt"] = MagicMock()

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))
for _k in list(sys.modules.keys()):
    if _k.startswith("src.") or _k == "src":
        sys.modules.pop(_k, None)

import src.vm_lifecycle as _vm_lifecycle_mod
from src.vm_lifecycle import VMLifecycle
from src.provisioner import VMProvisioner, VMProvisionerError
from src.ansible_manager import AnsibleManager


class TestVMLifecycleInit:
    """Verify constructor accepts VMProvisioner and AnsibleManager dependencies."""

    def test_stores_provisioner(self):
        prov = MagicMock(spec=VMProvisioner)
        am = MagicMock(spec=AnsibleManager)
        lc = VMLifecycle(prov, am)
        assert lc.provisioner is prov

    def test_stores_ansible_manager(self):
        prov = MagicMock(spec=VMProvisioner)
        am = MagicMock(spec=AnsibleManager)
        lc = VMLifecycle(prov, am)
        assert lc.ansible_manager is am


class TestProvisionManagementServer:
    """Verify provision_management_server delegates to provisioner correctly."""

    def _make_lifecycle(self):
        prov = MagicMock(spec=VMProvisioner)
        prov.conn = MagicMock()
        am = MagicMock(spec=AnsibleManager)
        return VMLifecycle(prov, am)

    @patch.object(_vm_lifecycle_mod, "create_and_start_vm", return_value=True)
    @patch("psutil.virtual_memory")
    @patch("psutil.cpu_count", return_value=16)
    def test_returns_true_on_success(self, mock_cpu, mock_mem, mock_create):
        mock_mem.return_value = MagicMock(available=16 * 1024**3)
        lc = self._make_lifecycle()
        lc.provisioner.create_vm_disk.return_value = "/fake/disk.qcow2"
        lc.provisioner.create_cloud_init_iso.return_value = "/fake/ci.iso"

        result = lc.provision_management_server({"host_ip": "10.0.0.1/24"}, "cloudstack-management-1", 1)
        assert result is True
        lc.provisioner.ensure_connection.assert_called_once()

    @patch.object(_vm_lifecycle_mod, "create_and_start_vm", return_value=False)
    @patch("psutil.virtual_memory")
    @patch("psutil.cpu_count", return_value=8)
    def test_returns_false_on_create_failure(self, mock_cpu, mock_mem, mock_create):
        mock_mem.return_value = MagicMock(available=4 * 1024**3)
        lc = self._make_lifecycle()
        lc.provisioner.create_vm_disk.return_value = "/fake/disk.qcow2"
        lc.provisioner.create_cloud_init_iso.return_value = "/fake/ci.iso"

        result = lc.provision_management_server({}, "cloudstack-management-1", 1)
        assert result is False

    @patch("psutil.virtual_memory")
    @patch("psutil.cpu_count", return_value=8)
    def test_returns_false_on_exception(self, mock_cpu, mock_mem):
        mock_mem.return_value = MagicMock(available=4 * 1024**3)
        lc = self._make_lifecycle()
        lc.provisioner.ensure_connection.side_effect = Exception("connection lost")

        result = lc.provision_management_server({}, "cloudstack-management-1", 1)
        assert result is False

    @patch.object(_vm_lifecycle_mod, "create_and_start_vm", return_value=True)
    @patch("psutil.virtual_memory")
    @patch("psutil.cpu_count", return_value=16)
    def test_uses_secondary_bridge_when_storage_separate(self, mock_cpu, mock_mem, mock_create):
        mock_mem.return_value = MagicMock(available=16 * 1024**3)
        lc = self._make_lifecycle()
        lc.provisioner.create_vm_disk.return_value = "/fake/disk.qcow2"
        lc.provisioner.create_cloud_init_iso.return_value = "/fake/ci.iso"

        lc.provision_management_server({"storage_separate": True}, "cloudstack-management-1", 1)

        # Verify create_and_start_vm was called with secondary_bridge='storagebr0'
        create_kwargs = mock_create.call_args
        assert "storagebr0" in str(create_kwargs)


class TestProvisionMysqlServer:
    """Verify provision_mysql_server delegates to provisioner correctly."""

    def _make_lifecycle(self):
        prov = MagicMock(spec=VMProvisioner)
        prov.conn = MagicMock()
        am = MagicMock(spec=AnsibleManager)
        return VMLifecycle(prov, am)

    @patch.object(_vm_lifecycle_mod, "create_and_start_vm", return_value=True)
    @patch("psutil.virtual_memory")
    @patch("psutil.cpu_count", return_value=16)
    def test_returns_true_on_success(self, mock_cpu, mock_mem, mock_create):
        mock_mem.return_value = MagicMock(available=16 * 1024**3)
        lc = self._make_lifecycle()
        lc.provisioner.create_vm_disk.return_value = "/fake/disk.qcow2"
        lc.provisioner.create_cloud_init_iso.return_value = "/fake/ci.iso"

        result = lc.provision_mysql_server({"host_ip": "10.0.0.1/24"})
        assert result is True

    @patch.object(_vm_lifecycle_mod, "create_and_start_vm", return_value=False)
    @patch("psutil.virtual_memory")
    @patch("psutil.cpu_count", return_value=8)
    def test_returns_false_on_create_failure(self, mock_cpu, mock_mem, mock_create):
        mock_mem.return_value = MagicMock(available=4 * 1024**3)
        lc = self._make_lifecycle()
        lc.provisioner.create_vm_disk.return_value = "/fake/disk.qcow2"
        lc.provisioner.create_cloud_init_iso.return_value = "/fake/ci.iso"

        result = lc.provision_mysql_server({})
        assert result is False


class TestConfigureVmsWithAnsible:
    """Verify configure_vms_with_ansible orchestrates Ansible correctly."""

    def _make_lifecycle(self):
        prov = MagicMock(spec=VMProvisioner)
        am = MagicMock(spec=AnsibleManager)
        return VMLifecycle(prov, am)

    @patch.object(_vm_lifecycle_mod, "save_state")
    @patch.object(_vm_lifecycle_mod, "time")
    def test_marks_state_provisioned_on_success(self, mock_time, mock_save):
        lc = self._make_lifecycle()
        lc.ansible_manager.get_vm_ips_from_config.return_value = {"mgmt": "10.0.0.10"}
        lc.provisioner.wait_for_vm_ready.return_value = True
        lc.ansible_manager.configure_mysql.return_value = True
        lc.ansible_manager.configure_management_servers.return_value = True

        # Stub the credentials module so the lazy import inside
        # configure_vms_with_ansible succeeds in the test environment.
        creds_mod = MagicMock()
        with patch.dict(sys.modules, {"src.credentials": creds_mod}):
            state = {}
            lc.configure_vms_with_ansible({"mgmt_ip": "10.0.0.10"}, state)

        assert state["ansible_configured"] is True
        assert state["provisioned"] is True

    @patch.object(_vm_lifecycle_mod, "save_state")
    @patch.object(_vm_lifecycle_mod, "time")
    def test_raises_when_vms_not_ready(self, mock_time, mock_save):
        lc = self._make_lifecycle()
        lc.ansible_manager.get_vm_ips_from_config.return_value = {"mgmt": "10.0.0.10"}
        lc.provisioner.wait_for_vm_ready.return_value = False

        with pytest.raises(VMProvisionerError, match="Not all VMs became ready"):
            lc.configure_vms_with_ansible({}, {})

    @patch.object(_vm_lifecycle_mod, "save_state")
    @patch.object(_vm_lifecycle_mod, "time")
    def test_raises_when_mysql_config_fails(self, mock_time, mock_save):
        lc = self._make_lifecycle()
        lc.ansible_manager.get_vm_ips_from_config.return_value = {"mgmt": "10.0.0.10"}
        lc.provisioner.wait_for_vm_ready.return_value = True
        lc.ansible_manager.configure_mysql.return_value = False

        with pytest.raises(VMProvisionerError, match="Failed to configure MySQL"):
            lc.configure_vms_with_ansible({}, {})


class TestProvisionHaproxyServer:
    """Verify provision_haproxy_server creates HAProxy VMs correctly."""

    def _make_lifecycle(self):
        prov = MagicMock(spec=VMProvisioner)
        prov.conn = MagicMock()
        am = MagicMock(spec=AnsibleManager)
        return VMLifecycle(prov, am)

    @patch.object(_vm_lifecycle_mod, "create_and_start_vm", return_value=True)
    @patch("psutil.virtual_memory")
    @patch("psutil.cpu_count", return_value=16)
    def test_returns_true_on_success(self, mock_cpu, mock_mem, mock_create):
        mock_mem.return_value = MagicMock(available=16 * 1024**3)
        lc = self._make_lifecycle()
        lc.provisioner.create_vm_disk.return_value = "/fake/disk.qcow2"
        lc.provisioner.create_cloud_init_iso.return_value = "/fake/ci.iso"

        config = {"ha_haproxy_ips": ["192.168.1.20", "192.168.1.21"]}
        result = lc.provision_haproxy_server(config, "cloudstack-haproxy-1", 1)
        assert result is True
        lc.provisioner.ensure_connection.assert_called_once()

    @patch.object(_vm_lifecycle_mod, "create_and_start_vm", return_value=False)
    @patch("psutil.virtual_memory")
    @patch("psutil.cpu_count", return_value=8)
    def test_returns_false_on_create_failure(self, mock_cpu, mock_mem, mock_create):
        mock_mem.return_value = MagicMock(available=4 * 1024**3)
        lc = self._make_lifecycle()
        lc.provisioner.create_vm_disk.return_value = "/fake/disk.qcow2"
        lc.provisioner.create_cloud_init_iso.return_value = "/fake/ci.iso"

        config = {"ha_haproxy_ips": ["192.168.1.20", "192.168.1.21"]}
        result = lc.provision_haproxy_server(config, "cloudstack-haproxy-1", 1)
        assert result is False

    @patch.object(_vm_lifecycle_mod, "create_and_start_vm", return_value=True)
    @patch("psutil.virtual_memory")
    @patch("psutil.cpu_count", return_value=16)
    def test_uses_smaller_disk_than_management(self, mock_cpu, mock_mem, mock_create):
        mock_mem.return_value = MagicMock(available=16 * 1024**3)
        lc = self._make_lifecycle()
        lc.provisioner.create_vm_disk.return_value = "/fake/disk.qcow2"
        lc.provisioner.create_cloud_init_iso.return_value = "/fake/ci.iso"

        config = {"ha_haproxy_ips": ["192.168.1.20", "192.168.1.21"]}
        lc.provision_haproxy_server(config, "cloudstack-haproxy-1", 1)

        # HAProxy uses 20GB disk (lighter than management's 50GB)
        lc.provisioner.create_vm_disk.assert_called_once_with(
            "cloudstack-haproxy-1", size_gb=20, config=config
        )


class TestProvisionMysqlServerHa:
    """Verify provision_mysql_server_ha creates HA MySQL VMs correctly."""

    def _make_lifecycle(self):
        prov = MagicMock(spec=VMProvisioner)
        prov.conn = MagicMock()
        am = MagicMock(spec=AnsibleManager)
        return VMLifecycle(prov, am)

    @patch.object(_vm_lifecycle_mod, "create_and_start_vm", return_value=True)
    @patch("psutil.virtual_memory")
    @patch("psutil.cpu_count", return_value=16)
    def test_returns_true_on_success(self, mock_cpu, mock_mem, mock_create):
        mock_mem.return_value = MagicMock(available=16 * 1024**3)
        lc = self._make_lifecycle()
        lc.provisioner.create_vm_disk.return_value = "/fake/disk.qcow2"
        lc.provisioner.create_cloud_init_iso.return_value = "/fake/ci.iso"

        config = {"ha_mysql_ips": ["192.168.1.11", "192.168.1.14", "192.168.1.15"]}
        result = lc.provision_mysql_server_ha(config, "cloudstack-mysql-2", 2)
        assert result is True

    @patch.object(_vm_lifecycle_mod, "create_and_start_vm", return_value=True)
    @patch("psutil.virtual_memory")
    @patch("psutil.cpu_count", return_value=16)
    def test_overrides_mysql_ip_in_config_copy(self, mock_cpu, mock_mem, mock_create):
        mock_mem.return_value = MagicMock(available=16 * 1024**3)
        lc = self._make_lifecycle()
        lc.provisioner.create_vm_disk.return_value = "/fake/disk.qcow2"
        lc.provisioner.create_cloud_init_iso.return_value = "/fake/ci.iso"

        config = {"ha_mysql_ips": ["192.168.1.11", "192.168.1.14", "192.168.1.15"]}
        lc.provision_mysql_server_ha(config, "cloudstack-mysql-2", 2)

        # The config copy passed to create_cloud_init_iso should have mysql_ip overridden
        call_args = lc.provisioner.create_cloud_init_iso.call_args
        config_passed = call_args[0][1]
        assert config_passed['mysql_ip'] == '192.168.1.14'


class TestProvisionHaUpgrade:
    """Verify provision_ha_upgrade orchestrates the full HA upgrade flow."""

    def _make_lifecycle(self):
        prov = MagicMock(spec=VMProvisioner)
        prov.conn = MagicMock()
        am = MagicMock(spec=AnsibleManager)
        return VMLifecycle(prov, am)

    def _ha_config(self, db_mode='auto'):
        return {
            'ha_mode': True,
            'db_mode': db_mode,
            'mgmt_ip': '192.168.1.10',
            'ha_mgmt_ips': ['192.168.1.10', '192.168.1.12', '192.168.1.13'],
            'ha_mysql_ips': ['192.168.1.11', '192.168.1.14', '192.168.1.15'],
            'ha_haproxy_ips': ['192.168.1.20', '192.168.1.21'],
            'ha_vip': '192.168.1.100',
        }

    @patch.object(_vm_lifecycle_mod, "save_state")
    @patch.object(_vm_lifecycle_mod, "time")
    @patch.object(_vm_lifecycle_mod, "create_and_start_vm", return_value=True)
    @patch("psutil.virtual_memory")
    @patch("psutil.cpu_count", return_value=16)
    def test_provisions_all_vms_and_configures_ansible(
        self, mock_cpu, mock_mem, mock_create, mock_time, mock_save
    ):
        mock_mem.return_value = MagicMock(available=16 * 1024**3)
        lc = self._make_lifecycle()
        lc.provisioner.download_base_image.return_value = True
        lc.provisioner.create_vm_disk.return_value = "/fake/disk.qcow2"
        lc.provisioner.create_cloud_init_iso.return_value = "/fake/ci.iso"
        lc.provisioner.wait_for_vm_ready.return_value = True
        lc.ansible_manager.get_vm_ips_from_config.return_value = {
            'cloudstack-management-1': '192.168.1.10',
            'cloudstack-management-2': '192.168.1.12',
            'cloudstack-management-3': '192.168.1.13',
            'cloudstack-mysql-1': '192.168.1.11',
            'cloudstack-mysql-2': '192.168.1.14',
            'cloudstack-mysql-3': '192.168.1.15',
        }
        lc.ansible_manager.configure_mysql.return_value = True
        lc.ansible_manager.configure_management_servers.return_value = True
        lc.ansible_manager.run_playbook.return_value = True

        config = self._ha_config()
        state = {}
        lc.provision_ha_upgrade(config, state)

        # All state keys should be set
        assert state['management_vm_2_created'] is True
        assert state['management_vm_3_created'] is True
        assert state['mysql_vm_2_created'] is True
        assert state['mysql_vm_3_created'] is True
        assert state['haproxy_vm_1_created'] is True
        assert state['haproxy_vm_2_created'] is True
        assert state['ha_ansible_configured'] is True

    @patch.object(_vm_lifecycle_mod, "save_state")
    @patch.object(_vm_lifecycle_mod, "time")
    @patch.object(_vm_lifecycle_mod, "create_and_start_vm", return_value=True)
    @patch("psutil.virtual_memory")
    @patch("psutil.cpu_count", return_value=16)
    def test_skips_mysql_when_db_mode_not_auto(
        self, mock_cpu, mock_mem, mock_create, mock_time, mock_save
    ):
        mock_mem.return_value = MagicMock(available=16 * 1024**3)
        lc = self._make_lifecycle()
        lc.provisioner.download_base_image.return_value = True
        lc.provisioner.create_vm_disk.return_value = "/fake/disk.qcow2"
        lc.provisioner.create_cloud_init_iso.return_value = "/fake/ci.iso"
        lc.provisioner.wait_for_vm_ready.return_value = True
        lc.ansible_manager.get_vm_ips_from_config.return_value = {
            'cloudstack-management-1': '192.168.1.10',
            'cloudstack-management-2': '192.168.1.12',
            'cloudstack-management-3': '192.168.1.13',
        }
        lc.ansible_manager.configure_management_servers.return_value = True
        lc.ansible_manager.run_playbook.return_value = True

        config = self._ha_config(db_mode='external')
        state = {}
        lc.provision_ha_upgrade(config, state)

        # MySQL VMs should NOT be created
        assert 'mysql_vm_2_created' not in state
        assert 'mysql_vm_3_created' not in state
        # Management and HAProxy should still be created
        assert state['management_vm_2_created'] is True
        assert state['haproxy_vm_1_created'] is True
        assert state['ha_ansible_configured'] is True

    @patch.object(_vm_lifecycle_mod, "save_state")
    @patch.object(_vm_lifecycle_mod, "create_and_start_vm", return_value=True)
    @patch("psutil.virtual_memory")
    @patch("psutil.cpu_count", return_value=16)
    def test_raises_on_base_image_failure(self, mock_cpu, mock_mem, mock_create, mock_save):
        mock_mem.return_value = MagicMock(available=16 * 1024**3)
        lc = self._make_lifecycle()
        lc.provisioner.download_base_image.return_value = False

        with pytest.raises(VMProvisionerError, match="Failed to download base image"):
            lc.provision_ha_upgrade(self._ha_config(), {})

    @patch.object(_vm_lifecycle_mod, "save_state")
    @patch.object(_vm_lifecycle_mod, "create_and_start_vm")
    @patch("psutil.virtual_memory")
    @patch("psutil.cpu_count", return_value=16)
    def test_raises_on_management_vm_failure(self, mock_cpu, mock_mem, mock_create, mock_save):
        mock_mem.return_value = MagicMock(available=16 * 1024**3)
        mock_create.return_value = False
        lc = self._make_lifecycle()
        lc.provisioner.download_base_image.return_value = True
        lc.provisioner.create_vm_disk.return_value = "/fake/disk.qcow2"
        lc.provisioner.create_cloud_init_iso.return_value = "/fake/ci.iso"

        with pytest.raises(VMProvisionerError, match="Failed to provision management server 1"):
            lc.provision_ha_upgrade(self._ha_config(), {})

    @patch.object(_vm_lifecycle_mod, "save_state")
    @patch.object(_vm_lifecycle_mod, "time")
    @patch.object(_vm_lifecycle_mod, "create_and_start_vm", return_value=True)
    @patch("psutil.virtual_memory")
    @patch("psutil.cpu_count", return_value=16)
    def test_skips_already_created_vms(
        self, mock_cpu, mock_mem, mock_create, mock_time, mock_save
    ):
        mock_mem.return_value = MagicMock(available=16 * 1024**3)
        lc = self._make_lifecycle()
        lc.provisioner.download_base_image.return_value = True
        lc.provisioner.create_vm_disk.return_value = "/fake/disk.qcow2"
        lc.provisioner.create_cloud_init_iso.return_value = "/fake/ci.iso"
        lc.provisioner.wait_for_vm_ready.return_value = True
        lc.ansible_manager.get_vm_ips_from_config.return_value = {
            'cloudstack-management-1': '192.168.1.10',
            'cloudstack-management-2': '192.168.1.12',
            'cloudstack-management-3': '192.168.1.13',
            'cloudstack-mysql-1': '192.168.1.11',
            'cloudstack-mysql-2': '192.168.1.14',
            'cloudstack-mysql-3': '192.168.1.15',
        }
        lc.ansible_manager.configure_mysql.return_value = True
        lc.ansible_manager.configure_management_servers.return_value = True
        lc.ansible_manager.run_playbook.return_value = True

        # Pre-set some state as already created
        state = {
            'management_vm_2_created': True,
            'mysql_vm_2_created': True,
            'haproxy_vm_1_created': True,
        }
        lc.provision_ha_upgrade(self._ha_config(), state)

        # Only the remaining VMs should trigger create_and_start_vm
        # management-1, management-3, mysql-1, mysql-3, haproxy-2 = 5 calls
        assert mock_create.call_count == 5
