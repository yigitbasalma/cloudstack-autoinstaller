"""Unit tests for NetworkSetup class (Requirement 1.1)."""

import os
import sys
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))
for _k in list(sys.modules.keys()):
    if _k.startswith("src.") or _k == "src":
        sys.modules.pop(_k, None)

import src.network_setup as _network_setup_mod
from src.network_setup import NetworkSetup
from src.ansible_manager import AnsibleManager


class TestNetworkSetupInit:
    """Verify constructor accepts AnsibleManager dependency."""

    def test_stores_ansible_manager(self):
        am = MagicMock(spec=AnsibleManager)
        ns = NetworkSetup(am)
        assert ns.ansible_manager is am


class TestNetworkSetupConfigure:
    """Verify configure() behaves identically to VController.configure_network."""

    def _make_setup(self, playbook_dir="/fake/playbooks"):
        am = MagicMock(spec=AnsibleManager)
        am.playbook_dir = playbook_dir
        return NetworkSetup(am)

    @patch.object(_network_setup_mod.os.path, "exists", return_value=False)
    def test_returns_false_when_playbook_missing(self, mock_exists):
        ns = self._make_setup()
        result = ns.configure({"host_ip": "10.0.0.1/24"})
        assert result is False

    @patch.object(_network_setup_mod, "subprocess")
    @patch.object(_network_setup_mod.os.path, "exists", return_value=True)
    def test_returns_true_on_success(self, mock_exists, mock_subprocess):
        mock_subprocess.run.return_value = MagicMock(returncode=0, stdout="ok", stderr="")
        ns = self._make_setup()
        result = ns.configure({"host_ip": "10.0.0.1/24"})
        assert result is True

    @patch.object(_network_setup_mod, "subprocess")
    @patch.object(_network_setup_mod.os.path, "exists", return_value=True)
    def test_returns_false_on_failure(self, mock_exists, mock_subprocess):
        mock_subprocess.run.return_value = MagicMock(returncode=1, stdout="", stderr="err")
        ns = self._make_setup()
        result = ns.configure({"host_ip": "10.0.0.1/24"})
        assert result is False

    @patch.object(_network_setup_mod, "subprocess")
    @patch.object(_network_setup_mod.os.path, "exists", return_value=True)
    def test_runs_correct_command(self, mock_exists, mock_subprocess):
        mock_subprocess.run.return_value = MagicMock(returncode=0, stdout="", stderr="")
        ns = self._make_setup("/opt/playbooks")
        ns.configure({})

        args = mock_subprocess.run.call_args
        cmd = args[0][0]
        assert cmd[0] == "ansible-playbook"
        assert "-i" in cmd
        assert "localhost," in cmd
        assert "--connection=local" in cmd
        assert cmd[-1] == "/opt/playbooks/network-config.yml"

    @patch.object(_network_setup_mod, "subprocess")
    @patch.object(_network_setup_mod.os.path, "exists", return_value=True)
    def test_returns_false_on_exception(self, mock_exists, mock_subprocess):
        mock_subprocess.run.side_effect = OSError("boom")
        ns = self._make_setup()
        result = ns.configure({})
        assert result is False
