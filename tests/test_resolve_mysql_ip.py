"""Unit tests for resolve_mysql_ip function."""

import pytest
from vcontroller.src.config import resolve_mysql_ip


class TestStandaloneMode:
    """Tests for standalone mode (ha_mode absent or False)."""

    def test_mysql_ip_present(self):
        """mysql_ip takes highest priority in standalone mode."""
        config = {'mysql_ip': '10.0.0.50', 'db_host': '10.0.0.99', 'mgmt_ip': '10.0.0.1'}
        assert resolve_mysql_ip(config) == '10.0.0.50'

    def test_db_host_fallback(self):
        """db_host used when mysql_ip is absent and db_host is non-localhost."""
        config = {'db_host': '10.0.0.99', 'mgmt_ip': '10.0.0.1'}
        assert resolve_mysql_ip(config) == '10.0.0.99'

    def test_db_host_localhost_skipped(self):
        """db_host='localhost' is skipped, falls through to mgmt_ip."""
        config = {'db_host': 'localhost', 'mgmt_ip': '192.168.1.10'}
        assert resolve_mysql_ip(config) == '192.168.1.11'

    def test_db_host_127_skipped(self):
        """db_host='127.0.0.1' is skipped, falls through to mgmt_ip."""
        config = {'db_host': '127.0.0.1', 'mgmt_ip': '192.168.1.10'}
        assert resolve_mysql_ip(config) == '192.168.1.11'

    def test_mgmt_ip_last_octet_increment(self):
        """Last resort: mgmt_ip last octet + 1."""
        config = {'mgmt_ip': '172.16.0.100'}
        assert resolve_mysql_ip(config) == '172.16.0.101'

    def test_mgmt_ip_default(self):
        """When nothing is set, uses default mgmt_ip 192.168.1.10 → .11."""
        config = {}
        assert resolve_mysql_ip(config) == '192.168.1.11'

    def test_malformed_mgmt_ip_raises(self):
        """Malformed mgmt_ip raises ValueError."""
        config = {'mgmt_ip': 'not-an-ip'}
        with pytest.raises(ValueError, match="Malformed mgmt_ip"):
            resolve_mysql_ip(config)

    def test_mgmt_ip_too_few_octets_raises(self):
        """mgmt_ip with wrong number of octets raises ValueError."""
        config = {'mgmt_ip': '192.168.1'}
        with pytest.raises(ValueError, match="Malformed mgmt_ip"):
            resolve_mysql_ip(config)

    def test_ha_mode_false_uses_standalone(self):
        """Explicit ha_mode=False uses standalone chain."""
        config = {'ha_mode': False, 'mysql_ip': '10.0.0.5'}
        assert resolve_mysql_ip(config) == '10.0.0.5'


class TestHAMode:
    """Tests for HA mode (ha_mode=True)."""

    def test_ha_mysql_ips_first(self):
        """First ha_mysql_ips entry takes priority."""
        config = {
            'ha_mode': True,
            'ha_mysql_ips': ['10.0.1.1', '10.0.1.2'],
            'ha_storage_ips': ['10.0.2.1'],
        }
        assert resolve_mysql_ip(config) == '10.0.1.1'

    def test_ha_storage_ips_fallback(self):
        """Falls back to first ha_storage_ips when ha_mysql_ips absent."""
        config = {
            'ha_mode': True,
            'ha_storage_ips': ['10.0.2.1', '10.0.2.2'],
        }
        assert resolve_mysql_ip(config) == '10.0.2.1'

    def test_ha_default_fallback(self):
        """Falls back to 192.168.1.11 when both lists absent."""
        config = {'ha_mode': True}
        assert resolve_mysql_ip(config) == '192.168.1.11'

    def test_ha_empty_mysql_ips_falls_through(self):
        """Empty ha_mysql_ips list falls through to ha_storage_ips."""
        config = {
            'ha_mode': True,
            'ha_mysql_ips': [],
            'ha_storage_ips': ['10.0.2.5'],
        }
        assert resolve_mysql_ip(config) == '10.0.2.5'

    def test_ha_empty_both_lists(self):
        """Empty lists for both fall back to default."""
        config = {
            'ha_mode': True,
            'ha_mysql_ips': [],
            'ha_storage_ips': [],
        }
        assert resolve_mysql_ip(config) == '192.168.1.11'
