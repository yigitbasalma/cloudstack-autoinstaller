"""
Unit tests for is_master config field handling.

Validates Requirements 1.3 and 1.4:
  - mode=create → is_master=True
  - mode=join   → is_master=False
"""

import importlib.util
import os
import sys
import tempfile
import yaml
import pytest
from unittest.mock import patch

# Direct file-based import to avoid sys.path conflicts with tui/src/config.py
_config_path = os.path.join(
    os.path.dirname(__file__), "..", "vcontroller", "src", "config.py"
)
# Ensure vcontroller is on sys.path so that internal imports within config.py resolve
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'vcontroller'))
_spec = importlib.util.spec_from_file_location("vc_config", _config_path)
_config_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_config_mod)
get_is_master = _config_mod.get_is_master
set_is_master = _config_mod.set_is_master
set_is_master_from_mode = _config_mod.set_is_master_from_mode


class TestGetIsMaster:
    """Tests for get_is_master()."""

    def test_returns_true_when_is_master_true(self):
        assert get_is_master({'is_master': True}) is True

    def test_returns_false_when_is_master_false(self):
        assert get_is_master({'is_master': False}) is False

    def test_fallback_create_mode(self):
        """When is_master key is absent, mode=create → True."""
        assert get_is_master({'mode': 'create'}) is True

    def test_fallback_join_mode(self):
        """When is_master key is absent, mode=join → False."""
        assert get_is_master({'mode': 'join'}) is False

    def test_fallback_unknown_mode(self):
        """When is_master key is absent and mode is unknown → False."""
        assert get_is_master({'mode': 'active'}) is False

    def test_fallback_no_mode(self):
        """When both is_master and mode are absent → False."""
        assert get_is_master({}) is False

    def test_explicit_overrides_mode(self):
        """Explicit is_master takes precedence over mode."""
        assert get_is_master({'is_master': False, 'mode': 'create'}) is False
        assert get_is_master({'is_master': True, 'mode': 'join'}) is True

    def test_loads_from_disk_when_no_config(self):
        """When config=None, load_config() is called."""
        with patch.object(_config_mod, 'load_config', return_value={'is_master': True}):
            assert get_is_master() is True

    def test_loads_from_disk_returns_false_on_none(self):
        """When load_config() returns None, defaults to False."""
        with patch.object(_config_mod, 'load_config', return_value=None):
            assert get_is_master() is False


class TestSetIsMaster:
    """Tests for set_is_master()."""

    def test_sets_true_in_config(self):
        config = {}
        with patch.object(_config_mod, 'save_config', return_value=True) as mock_save:
            result = set_is_master(True, config)
        assert result is True
        assert config['is_master'] is True
        mock_save.assert_called_once_with(config)

    def test_sets_false_in_config(self):
        config = {}
        with patch.object(_config_mod, 'save_config', return_value=True) as mock_save:
            result = set_is_master(False, config)
        assert result is True
        assert config['is_master'] is False
        mock_save.assert_called_once_with(config)

    def test_loads_config_when_none(self):
        with patch.object(_config_mod, 'load_config', return_value={'mode': 'create'}) as mock_load:
            with patch.object(_config_mod, 'save_config', return_value=True):
                set_is_master(True)
        mock_load.assert_called_once()

    def test_returns_false_on_save_failure(self):
        config = {}
        with patch.object(_config_mod, 'save_config', return_value=False):
            result = set_is_master(True, config)
        assert result is False


class TestSetIsMasterFromMode:
    """Tests for set_is_master_from_mode(). Validates Req 1.3, 1.4."""

    def test_create_sets_true(self):
        """Req 1.3: mode=create → is_master=True."""
        config = {}
        with patch.object(_config_mod, 'save_config', return_value=True):
            result = set_is_master_from_mode('create', config)
        assert result is True
        assert config['is_master'] is True

    def test_join_sets_false(self):
        """Req 1.4: mode=join → is_master=False."""
        config = {}
        with patch.object(_config_mod, 'save_config', return_value=True):
            result = set_is_master_from_mode('join', config)
        assert result is True
        assert config['is_master'] is False

    def test_unknown_mode_returns_false(self):
        config = {}
        result = set_is_master_from_mode('active', config)
        assert result is False
        assert 'is_master' not in config

    def test_empty_mode_returns_false(self):
        config = {}
        result = set_is_master_from_mode('', config)
        assert result is False
        assert 'is_master' not in config
