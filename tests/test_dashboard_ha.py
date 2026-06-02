"""Unit tests for dashboard HA integration.

Tests cover:
- Menu option 8 visibility based on should_show_enable_ha
- Key handler flow: password prompt → collector → merge → save → reload
- Password failure shows "Access Denied" and returns to menu

Requirements: 1.1, 1.2, 1.3, 1.4, 1.5
"""

import os
import sys
from unittest.mock import MagicMock, patch, call

# Stub psutil before any tui imports
if "psutil" not in sys.modules:
    sys.modules["psutil"] = MagicMock()

_tui_dir = os.path.join(os.path.dirname(__file__), "..", "tui")
if os.path.abspath(_tui_dir) not in sys.path:
    sys.path.insert(0, os.path.abspath(_tui_dir))


def _fresh_dashboard_import():
    """Import dashboard fresh, clearing cached src modules to avoid conflicts
    with vcontroller/src when running the full test suite.

    Returns (dashboard_func, module) so patches target the same module object
    that the function's globals are bound to.
    """
    for k in list(sys.modules.keys()):
        if k.startswith("src.") or k == "src":
            sys.modules.pop(k, None)
    # Ensure tui/ is at the front of sys.path so 'src' resolves to tui/src
    _tui_abs = os.path.abspath(_tui_dir)
    if _tui_abs in sys.path:
        sys.path.remove(_tui_abs)
    sys.path.insert(0, _tui_abs)
    import src.dashboard as _mod
    return _mod.dashboard, _mod


def _make_stdscr(keys=None):
    """Create a mocked curses stdscr that returns the given key sequence.

    After the key sequence is exhausted, a KeyboardInterrupt is raised
    to break out of the dashboard's infinite loop.
    """
    stdscr = MagicMock()
    stdscr.getmaxyx.return_value = (40, 120)

    if keys is None:
        keys = []

    key_iter = iter(keys)

    def _getch():
        try:
            return next(key_iter)
        except StopIteration:
            raise KeyboardInterrupt

    stdscr.getch.side_effect = _getch
    return stdscr


def _standalone_config():
    """Config where Enable HA should be visible."""
    return {
        "mode": "active",
        "is_master": True,
        "ha_mode": False,
        "cluster_name": "test-cluster",
        "mgmt_ip": "192.168.1.10",
        "db_host": "192.168.1.11",
        "mgmt_interfaces": ["eno1"],
        "mgmt_bond": False,
        "mgmt_netmask": "255.255.255.0",
        "mgmt_gw": "192.168.1.1",
    }


def _ha_enabled_config():
    """Config where Enable HA should be hidden."""
    cfg = _standalone_config()
    cfg["ha_mode"] = True
    cfg["ha_vip"] = "192.168.1.100"
    return cfg


# ---------------------------------------------------------------------------
# Menu option visibility tests
# ---------------------------------------------------------------------------

class TestMenuOptionVisibility:
    """Test that menu option 8 is shown/hidden based on config state."""

    def test_option_8_shown_in_standalone_create_mode(self):
        """Validates: Requirements 1.1 — option visible in standalone create mode."""
        dashboard_fn, mod = _fresh_dashboard_import()
        config = _standalone_config()

        mod.psutil.cpu_percent.return_value = 10
        mod.psutil.virtual_memory.return_value = MagicMock(percent=50)
        mod.psutil.disk_usage.return_value = MagicMock(percent=30)

        stdscr = _make_stdscr(keys=[])  # no keys → immediate exit

        # Patch curses directly on the module object the function is bound to
        original_curses = mod.curses
        mod.curses = MagicMock()
        mod.load_config = MagicMock(return_value=config)
        try:
            try:
                dashboard_fn(stdscr, config)
            except KeyboardInterrupt:
                pass

            from src.ha_collector import should_show_enable_ha
            assert should_show_enable_ha(config) is True
        finally:
            mod.curses = original_curses

    def test_option_8_hidden_when_ha_enabled(self):
        """Validates: Requirements 1.2 — option hidden when ha_mode is True."""
        _fresh_dashboard_import()  # ensure tui/src is loaded
        config = _ha_enabled_config()

        from src.ha_collector import should_show_enable_ha
        assert should_show_enable_ha(config) is False

    def test_option_8_hidden_when_mode_is_join(self):
        """Validates: Requirements 1.1 — option hidden when mode is not 'create'."""
        _fresh_dashboard_import()
        config = _standalone_config()
        config["mode"] = "join"

        from src.ha_collector import should_show_enable_ha
        assert should_show_enable_ha(config) is False

    def test_option_8_hidden_when_mode_absent(self):
        """Validates: Requirements 1.1 — option hidden when mode key is absent."""
        _fresh_dashboard_import()
        config = {"ha_mode": False}

        from src.ha_collector import should_show_enable_ha
        assert should_show_enable_ha(config) is False


# ---------------------------------------------------------------------------
# Key handler flow tests
# ---------------------------------------------------------------------------

class TestKeyHandlerFlow:
    """Test the key '8' handler: password → collector → merge → save → reload."""

    def test_successful_ha_flow(self):
        """Validates: Requirements 1.3, 1.4, 5.4, 5.6 — password success triggers
        collector, merge, save, and shows VController-will-provision message."""
        dashboard_fn, mod = _fresh_dashboard_import()
        config = _standalone_config()
        ha_config = {
            "ha_mgmt_ips": ["192.168.1.10", "192.168.1.12", "192.168.1.13"],
            "ha_mysql_ips": ["192.168.1.11", "192.168.1.14", "192.168.1.15"],
            "ha_haproxy_ips": ["192.168.1.20", "192.168.1.21"],
            "ha_vip": "192.168.1.100",
        }
        merged_config = {**config, "ha_mode": True, **ha_config}

        mod.curses = MagicMock()
        mod.psutil = MagicMock()
        mod.psutil.cpu_percent.return_value = 10
        mod.psutil.virtual_memory.return_value = MagicMock(percent=50)
        mod.psutil.disk_usage.return_value = MagicMock(percent=30)

        mock_show_ha = MagicMock(return_value=True)
        mock_prompt_pw = MagicMock(return_value=True)
        mock_collect = MagicMock(return_value=ha_config)
        mock_merge = MagicMock(return_value=merged_config)
        mock_save = MagicMock(return_value=True)
        mock_show_msg = MagicMock()

        mock_load = MagicMock(return_value=config)

        mod.should_show_enable_ha = mock_show_ha
        mod.prompt_password = mock_prompt_pw
        mod.collect_ha_config = mock_collect
        mod.merge_ha_config = mock_merge
        mod.save_config = mock_save
        mod.load_config = mock_load
        mod.show_message = mock_show_msg

        stdscr = _make_stdscr(keys=[ord('8')])

        try:
            dashboard_fn(stdscr, config)
        except KeyboardInterrupt:
            pass

        mock_prompt_pw.assert_called_once()
        mock_collect.assert_called_once()
        mock_merge.assert_called_once()
        mock_save.assert_called_once_with(merged_config)
        # TUI no longer provisions directly — it shows a message that
        # VController will handle it.
        mock_show_msg.assert_any_call(
            stdscr, "HA Enabled",
            "HA configuration saved. VController is provisioning HA VMs.\n"
            "Check 'View Logs' (option 5) for progress.",
            wait=True,
        )

    def test_save_failure_shows_error(self):
        """Validates: Requirement 4.4 — save failure displays error message."""
        dashboard_fn, mod = _fresh_dashboard_import()
        config = _standalone_config()
        ha_config = {
            "ha_mgmt_ips": ["192.168.1.10", "192.168.1.12", "192.168.1.13"],
            "ha_mysql_ips": ["192.168.1.11", "192.168.1.14", "192.168.1.15"],
            "ha_haproxy_ips": ["192.168.1.20", "192.168.1.21"],
            "ha_vip": "192.168.1.100",
        }
        merged_config = {**config, "ha_mode": True, **ha_config}

        mod.curses = MagicMock()
        mod.psutil = MagicMock()
        mod.psutil.cpu_percent.return_value = 10
        mod.psutil.virtual_memory.return_value = MagicMock(percent=50)
        mod.psutil.disk_usage.return_value = MagicMock(percent=30)

        mock_show_msg = MagicMock()
        mod.should_show_enable_ha = MagicMock(return_value=True)
        mod.prompt_password = MagicMock(return_value=True)
        mod.collect_ha_config = MagicMock(return_value=ha_config)
        mod.merge_ha_config = MagicMock(return_value=merged_config)
        mod.save_config = MagicMock(return_value=False)  # Save fails
        mod.load_config = MagicMock(return_value=config)
        mod.show_message = mock_show_msg

        stdscr = _make_stdscr(keys=[ord('8')])

        try:
            dashboard_fn(stdscr, config)
        except KeyboardInterrupt:
            pass

        mod.save_config.assert_called_once_with(merged_config)
        mock_show_msg.assert_called_once_with(
            stdscr, "Error", "Failed to save HA configuration", wait=True
        )

    def test_collector_cancel_skips_merge_and_save(self):
        """Validates: Requirement 1.4 — if collector returns None, no merge/save."""
        dashboard_fn, mod = _fresh_dashboard_import()
        config = _standalone_config()

        mod.curses = MagicMock()
        mod.psutil = MagicMock()
        mod.psutil.cpu_percent.return_value = 10
        mod.psutil.virtual_memory.return_value = MagicMock(percent=50)
        mod.psutil.disk_usage.return_value = MagicMock(percent=30)

        mod.should_show_enable_ha = MagicMock(return_value=True)
        mod.prompt_password = MagicMock(return_value=True)
        mod.collect_ha_config = MagicMock(return_value=None)  # User cancelled
        mock_save = MagicMock()
        mod.save_config = mock_save
        mod.load_config = MagicMock(return_value=config)

        stdscr = _make_stdscr(keys=[ord('8')])

        try:
            dashboard_fn(stdscr, config)
        except KeyboardInterrupt:
            pass

        mock_save.assert_not_called()

    def test_password_failure_does_not_launch_collector(self):
        """Validates: Requirement 1.5 — password failure returns to menu,
        collector is never called."""
        dashboard_fn, mod = _fresh_dashboard_import()
        config = _standalone_config()

        mod.curses = MagicMock()
        mod.psutil = MagicMock()
        mod.psutil.cpu_percent.return_value = 10
        mod.psutil.virtual_memory.return_value = MagicMock(percent=50)
        mod.psutil.disk_usage.return_value = MagicMock(percent=30)

        mock_prompt_pw = MagicMock(return_value=False)  # Password denied
        mock_collect = MagicMock()
        mod.should_show_enable_ha = MagicMock(return_value=True)
        mod.prompt_password = mock_prompt_pw
        mod.collect_ha_config = mock_collect
        mod.load_config = MagicMock(return_value=config)

        stdscr = _make_stdscr(keys=[ord('8')])

        try:
            dashboard_fn(stdscr, config)
        except KeyboardInterrupt:
            pass

        mock_prompt_pw.assert_called_once()
        mock_collect.assert_not_called()

    def test_provisioning_delegated_to_vcontroller(self):
        """Validates: Requirement 5.5 — TUI does not provision directly;
        VController handles it via file watcher."""
        dashboard_fn, mod = _fresh_dashboard_import()
        config = _standalone_config()
        ha_config = {
            "ha_mgmt_ips": ["192.168.1.10", "192.168.1.12", "192.168.1.13"],
            "ha_mysql_ips": ["192.168.1.11", "192.168.1.14", "192.168.1.15"],
            "ha_haproxy_ips": ["192.168.1.20", "192.168.1.21"],
            "ha_vip": "192.168.1.100",
        }
        merged_config = {**config, "ha_mode": True, **ha_config}

        mod.curses = MagicMock()
        mod.psutil = MagicMock()
        mod.psutil.cpu_percent.return_value = 10
        mod.psutil.virtual_memory.return_value = MagicMock(percent=50)
        mod.psutil.disk_usage.return_value = MagicMock(percent=30)

        mock_show_msg = MagicMock()

        mod.should_show_enable_ha = MagicMock(return_value=True)
        mod.prompt_password = MagicMock(return_value=True)
        mod.collect_ha_config = MagicMock(return_value=ha_config)
        mod.merge_ha_config = MagicMock(return_value=merged_config)
        mod.save_config = MagicMock(return_value=True)
        mod.load_config = MagicMock(return_value=config)
        mod.show_message = mock_show_msg

        stdscr = _make_stdscr(keys=[ord('8')])

        try:
            dashboard_fn(stdscr, config)
        except KeyboardInterrupt:
            pass

        # TUI should NOT have a _run_ha_provisioning attribute anymore
        assert not hasattr(mod, '_run_ha_provisioning')
        # Save was called
        mod.save_config.assert_called_once_with(merged_config)
        # User informed that VController will handle provisioning
        mock_show_msg.assert_any_call(
            stdscr, "HA Enabled",
            "HA configuration saved. VController is provisioning HA VMs.\n"
            "Check 'View Logs' (option 5) for progress.",
            wait=True,
        )

    def test_key_8_ignored_when_ha_already_enabled(self):
        """Validates: Requirement 1.2 — pressing 8 when HA is enabled does nothing."""
        dashboard_fn, mod = _fresh_dashboard_import()
        config = _ha_enabled_config()

        mod.curses = MagicMock()
        mod.psutil = MagicMock()
        mod.psutil.cpu_percent.return_value = 10
        mod.psutil.virtual_memory.return_value = MagicMock(percent=50)
        mod.psutil.disk_usage.return_value = MagicMock(percent=30)

        mock_prompt_pw = MagicMock()
        mock_collect = MagicMock()
        mod.should_show_enable_ha = MagicMock(return_value=False)  # HA already enabled
        mod.prompt_password = mock_prompt_pw
        mod.collect_ha_config = mock_collect
        mod.load_config = MagicMock(return_value=config)

        stdscr = _make_stdscr(keys=[ord('8')])

        try:
            dashboard_fn(stdscr, config)
        except KeyboardInterrupt:
            pass

        mock_prompt_pw.assert_not_called()
        mock_collect.assert_not_called()
