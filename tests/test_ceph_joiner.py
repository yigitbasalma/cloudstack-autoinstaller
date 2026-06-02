"""Unit tests for CephJoiner class (Requirement 1.3)."""

import os
import sys
import json
from unittest.mock import MagicMock, patch, mock_open

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))

import src.ceph_joiner as _ceph_joiner_mod
from src.ceph_joiner import CephJoiner
from src.ceph_manager import CephManager
from src.ansible_manager import AnsibleManager


class TestCephJoinerInit:
    """Verify constructor accepts CephManager dependency."""

    def test_stores_ceph_manager(self):
        cm = MagicMock(spec=CephManager)
        cj = CephJoiner(cm)
        assert cj.ceph_manager is cm


class TestDeployCeph:
    """Verify deploy_ceph delegates to AnsibleManager correctly."""

    def _make_joiner(self):
        cm = MagicMock(spec=CephManager)
        return CephJoiner(cm)

    def test_returns_false_when_no_osd_disks(self):
        cj = self._make_joiner()
        am = MagicMock(spec=AnsibleManager)
        result = cj.deploy_ceph({}, am)
        assert result is False

    def test_returns_true_on_success(self):
        cj = self._make_joiner()
        am = MagicMock(spec=AnsibleManager)
        am.run_playbook.return_value = True
        config = {'ceph_osd_disks': ['/dev/sdb'], 'host_ip': '10.0.0.1/24'}
        result = cj.deploy_ceph(config, am)
        assert result is True
        am.run_playbook.assert_called_once()

    def test_returns_false_on_playbook_failure(self):
        cj = self._make_joiner()
        am = MagicMock(spec=AnsibleManager)
        am.run_playbook.return_value = False
        config = {'ceph_osd_disks': ['/dev/sdb'], 'host_ip': '10.0.0.1/24'}
        result = cj.deploy_ceph(config, am)
        assert result is False

    def test_uses_storage_ip_when_storage_separate(self):
        cj = self._make_joiner()
        am = MagicMock(spec=AnsibleManager)
        am.run_playbook.return_value = True
        config = {
            'ceph_osd_disks': ['/dev/sdb'],
            'storage_separate': True,
            'storage_ip': '10.0.1.5',
        }
        cj.deploy_ceph(config, am)
        call_args = am.run_playbook.call_args
        extra_vars = call_args[0][1]
        assert extra_vars['ceph_mon_ip'] == '10.0.1.5'

    def test_uses_host_ip_when_storage_not_separate(self):
        cj = self._make_joiner()
        am = MagicMock(spec=AnsibleManager)
        am.run_playbook.return_value = True
        config = {
            'ceph_osd_disks': ['/dev/sdb'],
            'host_ip': '10.0.0.1/24',
        }
        cj.deploy_ceph(config, am)
        call_args = am.run_playbook.call_args
        extra_vars = call_args[0][1]
        assert extra_vars['ceph_mon_ip'] == '10.0.0.1/24'

    def test_returns_false_on_exception(self):
        cj = self._make_joiner()
        am = MagicMock(spec=AnsibleManager)
        am.run_playbook.side_effect = Exception("boom")
        config = {'ceph_osd_disks': ['/dev/sdb']}
        result = cj.deploy_ceph(config, am)
        assert result is False


class TestJoinCephCluster:
    """Verify join_ceph_cluster orchestrates CephManager correctly."""

    def _make_joiner(self):
        cm = MagicMock(spec=CephManager)
        return CephJoiner(cm)

    def test_returns_true_when_no_osd_disks(self):
        cj = self._make_joiner()
        result = cj.join_ceph_cluster({})
        assert result is True

    def test_returns_false_when_no_mgmt_server(self):
        cj = self._make_joiner()
        result = cj.join_ceph_cluster({'ceph_osd_disks': ['/dev/sdb']})
        assert result is False

    @patch.object(CephJoiner, '_fetch_ceph_config', return_value=False)
    def test_returns_false_when_fetch_config_fails(self, mock_fetch):
        cj = self._make_joiner()
        config = {
            'ceph_osd_disks': ['/dev/sdb'],
            'mgmt_server': '10.0.0.10',
            'host_ip': '10.0.0.20/24',
        }
        result = cj.join_ceph_cluster(config)
        assert result is False

    @patch.object(CephJoiner, '_fetch_ceph_config', return_value=True)
    def test_adds_osds_when_already_in_cluster(self, mock_fetch):
        cj = self._make_joiner()
        cj.ceph_manager.is_node_in_cluster.return_value = True
        cj.ceph_manager._resolve_remote_hostname.return_value = 'node-20'
        config = {
            'ceph_osd_disks': ['/dev/sdb'],
            'mgmt_server': '10.0.0.10',
            'host_ip': '10.0.0.20/24',
        }
        result = cj.join_ceph_cluster(config)
        assert result is True
        # add_osds should be called with the resolved hostname, not the IP
        cj.ceph_manager.add_osds.assert_called_once_with('node-20', ['/dev/sdb'])

    @patch.object(CephJoiner, '_fetch_ceph_config', return_value=True)
    def test_adds_node_to_cluster_on_success(self, mock_fetch):
        cj = self._make_joiner()
        cj.ceph_manager.is_node_in_cluster.return_value = False
        cj.ceph_manager.add_node_to_cluster.return_value = True
        cj.ceph_manager.get_cluster_size.return_value = 2
        cj.ceph_manager.get_cluster_health.return_value = "HEALTH_OK"
        config = {
            'ceph_osd_disks': ['/dev/sdb'],
            'mgmt_server': '10.0.0.10',
            'host_ip': '10.0.0.20/24',
            'hostname': 'node2',
        }
        result = cj.join_ceph_cluster(config)
        assert result is True
        cj.ceph_manager.add_node_to_cluster.assert_called_once_with(
            '10.0.0.20', 'node2', osd_disks=['/dev/sdb']
        )

    @patch.object(CephJoiner, '_fetch_ceph_config', return_value=True)
    def test_returns_false_when_add_node_fails(self, mock_fetch):
        cj = self._make_joiner()
        cj.ceph_manager.is_node_in_cluster.return_value = False
        cj.ceph_manager.add_node_to_cluster.return_value = False
        config = {
            'ceph_osd_disks': ['/dev/sdb'],
            'mgmt_server': '10.0.0.10',
            'host_ip': '10.0.0.20/24',
        }
        result = cj.join_ceph_cluster(config)
        assert result is False

    @patch.object(CephJoiner, '_fetch_ceph_config', return_value=True)
    def test_returns_false_on_exception(self, mock_fetch):
        cj = self._make_joiner()
        cj.ceph_manager.is_node_in_cluster.side_effect = Exception("connection lost")
        config = {
            'ceph_osd_disks': ['/dev/sdb'],
            'mgmt_server': '10.0.0.10',
            'host_ip': '10.0.0.20/24',
        }
        result = cj.join_ceph_cluster(config)
        assert result is False


class TestFetchCephConfig:
    """Verify _fetch_ceph_config fetches and writes Ceph config files."""

    def _make_joiner(self):
        cm = MagicMock(spec=CephManager)
        return CephJoiner(cm)

    @patch("urllib.request.urlopen")
    @patch("urllib.request.Request")
    def test_returns_false_on_network_error(self, mock_req_cls, mock_urlopen):
        import urllib.error
        mock_urlopen.side_effect = urllib.error.URLError("unreachable")
        cj = self._make_joiner()
        result = cj._fetch_ceph_config("10.0.0.10")
        assert result is False

    @patch("urllib.request.urlopen")
    @patch("urllib.request.Request")
    def test_returns_false_when_ceph_conf_empty(self, mock_req_cls, mock_urlopen):
        resp = MagicMock()
        resp.read.return_value = json.dumps({"ceph_conf": "", "ceph_keyring": ""}).encode()
        resp.__enter__ = lambda s: s
        resp.__exit__ = MagicMock(return_value=False)
        mock_urlopen.return_value = resp
        cj = self._make_joiner()
        result = cj._fetch_ceph_config("10.0.0.10")
        assert result is False

    @patch.object(_ceph_joiner_mod.os, "chmod")
    @patch.object(_ceph_joiner_mod.os, "makedirs")
    @patch("builtins.open", mock_open())
    @patch("urllib.request.urlopen")
    @patch("urllib.request.Request")
    def test_returns_true_on_success(self, mock_req_cls, mock_urlopen, mock_mkdirs, mock_chmod):
        resp = MagicMock()
        resp.read.return_value = json.dumps({
            "ceph_conf": "[global]\nfsid = abc",
            "ceph_keyring": "keydata",
        }).encode()
        resp.__enter__ = lambda s: s
        resp.__exit__ = MagicMock(return_value=False)
        mock_urlopen.return_value = resp
        cj = self._make_joiner()
        result = cj._fetch_ceph_config("10.0.0.10")
        assert result is True

    @patch.object(_ceph_joiner_mod.os, "chmod")
    @patch.object(_ceph_joiner_mod.os, "makedirs")
    @patch("builtins.open", side_effect=OSError("permission denied"))
    @patch("urllib.request.urlopen")
    @patch("urllib.request.Request")
    def test_returns_false_on_write_error(self, mock_req_cls, mock_urlopen, mock_open_fn, mock_mkdirs, mock_chmod):
        resp = MagicMock()
        resp.read.return_value = json.dumps({
            "ceph_conf": "[global]\nfsid = abc",
            "ceph_keyring": "keydata",
        }).encode()
        resp.__enter__ = lambda s: s
        resp.__exit__ = MagicMock(return_value=False)
        mock_urlopen.return_value = resp
        cj = self._make_joiner()
        result = cj._fetch_ceph_config("10.0.0.10")
        assert result is False
