"""
Unit tests for VMRebalancer.calculate_optimal_placement and plan_migrations.

Validates VM distribution across nodes in standalone and HA modes.
MySQL VMs use generic 'mysql' slots — the actual VM chosen for migration
is determined dynamically by plan_migrations based on GR role.
"""

import sys
import os
from unittest.mock import MagicMock, patch

# Stub libvirt before importing rebalancer
if "libvirt" not in sys.modules:
    sys.modules["libvirt"] = MagicMock()

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))
for _k in list(sys.modules.keys()):
    if _k.startswith("src.") or _k == "src":
        sys.modules.pop(_k, None)

import src.rebalancer as _rebalancer_mod
from src.rebalancer import VMRebalancer


def _make_rebalancer():
    with patch.object(VMRebalancer, "__init__", lambda self: None):
        rb = VMRebalancer()
        rb.local_conn = None
        return rb


def _nodes(*ips):
    return [{'ip': ip} for ip in ips]


# ---------------------------------------------------------------------------
# Placement tests
# ---------------------------------------------------------------------------

class TestStandalonePlacement:
    def test_single_node_all_vms_local(self):
        rb = _make_rebalancer()
        result = rb.calculate_optimal_placement(
            _nodes('10.0.0.1'), {'ha_mode': False}
        )
        assert result == {
            '10.0.0.1': ['cloudstack-management-1', 'cloudstack-mysql-1']
        }

    def test_two_nodes_keeps_vms_on_coordinator(self):
        """Standalone mode: all CloudStack VMs stay on coordinator (lowest IP),
        second node is just a hypervisor for CloudStack workloads."""
        rb = _make_rebalancer()
        result = rb.calculate_optimal_placement(
            _nodes('10.0.0.2', '10.0.0.1'), {'ha_mode': False}
        )
        assert result == {
            '10.0.0.1': ['cloudstack-management-1', 'cloudstack-mysql-1'],
        }


class TestHASingleNode:
    def test_all_ha_vms_on_single_node(self):
        rb = _make_rebalancer()
        result = rb.calculate_optimal_placement(
            _nodes('10.0.0.1'), {'ha_mode': True}
        )
        vms = result['10.0.0.1']
        assert 'cloudstack-management-1' in vms
        assert 'cloudstack-management-2' in vms
        assert 'cloudstack-management-3' in vms
        assert vms.count('mysql') == 3
        assert 'cloudstack-haproxy-1' in vms
        assert 'cloudstack-haproxy-2' in vms
        assert len(vms) == 8


class TestHATwoNodes:
    """HA mode with 2 nodes: 1 mgmt, 1 mysql slot, 1 haproxy on node 2."""

    def test_node2_gets_1_mgmt_1_mysql_slot_1_haproxy(self):
        rb = _make_rebalancer()
        result = rb.calculate_optimal_placement(
            _nodes('10.0.0.1', '10.0.0.2'), {'ha_mode': True}
        )
        node2_vms = result['10.0.0.2']
        assert 'cloudstack-management-2' in node2_vms
        assert node2_vms.count('mysql') == 1
        assert 'cloudstack-haproxy-1' in node2_vms
        assert len(node2_vms) == 3

    def test_node1_keeps_remaining_vms(self):
        rb = _make_rebalancer()
        result = rb.calculate_optimal_placement(
            _nodes('10.0.0.1', '10.0.0.2'), {'ha_mode': True}
        )
        node1_vms = result['10.0.0.1']
        assert 'cloudstack-management-1' in node1_vms
        assert 'cloudstack-management-3' in node1_vms
        assert node1_vms.count('mysql') == 2
        assert 'cloudstack-haproxy-2' in node1_vms
        assert len(node1_vms) == 5

    def test_total_slot_count_is_8(self):
        rb = _make_rebalancer()
        result = rb.calculate_optimal_placement(
            _nodes('10.0.0.1', '10.0.0.2'), {'ha_mode': True}
        )
        total = sum(len(vms) for vms in result.values())
        assert total == 8

    def test_sorted_by_ip(self):
        rb = _make_rebalancer()
        r1 = rb.calculate_optimal_placement(
            _nodes('10.0.0.2', '10.0.0.1'), {'ha_mode': True}
        )
        r2 = rb.calculate_optimal_placement(
            _nodes('10.0.0.1', '10.0.0.2'), {'ha_mode': True}
        )
        assert r1 == r2


class TestHAThreeNodes:
    def test_each_node_gets_mgmt_and_mysql_slot(self):
        rb = _make_rebalancer()
        result = rb.calculate_optimal_placement(
            _nodes('10.0.0.1', '10.0.0.2', '10.0.0.3'), {'ha_mode': True}
        )
        for ip in ('10.0.0.1', '10.0.0.2', '10.0.0.3'):
            vms = result[ip]
            mgmt = [v for v in vms if v.startswith('cloudstack-management')]
            assert len(mgmt) == 1
            assert vms.count('mysql') == 1

    def test_haproxy_on_first_two_nodes(self):
        rb = _make_rebalancer()
        result = rb.calculate_optimal_placement(
            _nodes('10.0.0.1', '10.0.0.2', '10.0.0.3'), {'ha_mode': True}
        )
        assert 'cloudstack-haproxy-1' in result['10.0.0.1']
        assert 'cloudstack-haproxy-2' in result['10.0.0.2']
        assert 'cloudstack-haproxy-1' not in result['10.0.0.3']
        assert 'cloudstack-haproxy-2' not in result['10.0.0.3']

    def test_total_slot_count_is_8(self):
        rb = _make_rebalancer()
        result = rb.calculate_optimal_placement(
            _nodes('10.0.0.1', '10.0.0.2', '10.0.0.3'), {'ha_mode': True}
        )
        total = sum(len(vms) for vms in result.values())
        assert total == 8


# ---------------------------------------------------------------------------
# plan_migrations tests — dynamic MySQL selection
# ---------------------------------------------------------------------------

class TestPlanMigrationsNonMySQL:
    """Non-MySQL VMs are matched by exact name."""

    def test_management_vm_migrates_when_misplaced(self):
        rb = _make_rebalancer()
        current = {
            '10.0.0.1': ['cloudstack-management-1', 'cloudstack-management-2'],
            '10.0.0.2': [],
        }
        optimal = {
            '10.0.0.1': ['cloudstack-management-1'],
            '10.0.0.2': ['cloudstack-management-2'],
        }
        migrations = rb.plan_migrations(current, optimal)
        assert len(migrations) == 1
        assert migrations[0]['vm'] == 'cloudstack-management-2'
        assert migrations[0]['from'] == '10.0.0.1'
        assert migrations[0]['to'] == '10.0.0.2'

    def test_no_migration_when_already_optimal(self):
        rb = _make_rebalancer()
        current = {
            '10.0.0.1': ['cloudstack-management-1'],
            '10.0.0.2': ['cloudstack-management-2'],
        }
        optimal = {
            '10.0.0.1': ['cloudstack-management-1'],
            '10.0.0.2': ['cloudstack-management-2'],
        }
        migrations = rb.plan_migrations(current, optimal)
        assert len(migrations) == 0


class TestPlanMigrationsMySQLDynamic:
    """MySQL VMs are selected dynamically based on GR role."""

    @patch.object(_rebalancer_mod, "log")
    def test_prefers_replica_over_primary(self, mock_log):
        rb = _make_rebalancer()

        # All 3 mysql VMs on node 1, need 1 on node 2
        current = {
            '10.0.0.1': ['cloudstack-mysql-1', 'cloudstack-mysql-2', 'cloudstack-mysql-3'],
            '10.0.0.2': [],
        }
        optimal = {
            '10.0.0.1': ['mysql', 'mysql'],
            '10.0.0.2': ['mysql'],
        }

        # mysql-1 is primary, mysql-2 and mysql-3 are replicas
        def fake_is_primary(vm_name, hypervisor_ip):
            return vm_name == 'cloudstack-mysql-1'

        rb._is_mysql_gr_primary = fake_is_primary
        rb._failover_mysql_gr_primary = MagicMock()

        migrations = rb.plan_migrations(current, optimal)

        mysql_migrations = [m for m in migrations if 'mysql' in m['vm']]
        assert len(mysql_migrations) == 1
        # Should pick a replica, not the primary
        assert mysql_migrations[0]['vm'] in ('cloudstack-mysql-2', 'cloudstack-mysql-3')
        assert mysql_migrations[0]['to'] == '10.0.0.2'
        # Failover should NOT have been called
        rb._failover_mysql_gr_primary.assert_not_called()

    @patch.object(_rebalancer_mod, "log")
    def test_failover_when_only_primary_available(self, mock_log):
        rb = _make_rebalancer()

        # Only primary on node 1, need to move it
        current = {
            '10.0.0.1': ['cloudstack-mysql-1'],
            '10.0.0.2': ['cloudstack-mysql-2', 'cloudstack-mysql-3'],
        }
        optimal = {
            '10.0.0.1': [],
            '10.0.0.2': ['mysql', 'mysql', 'mysql'],
        }

        # mysql-1 is primary
        def fake_is_primary(vm_name, hypervisor_ip):
            return vm_name == 'cloudstack-mysql-1'

        rb._is_mysql_gr_primary = fake_is_primary
        rb._failover_mysql_gr_primary = MagicMock(return_value=True)

        migrations = rb.plan_migrations(current, optimal)

        mysql_migrations = [m for m in migrations if 'mysql' in m['vm']]
        assert len(mysql_migrations) == 1
        assert mysql_migrations[0]['vm'] == 'cloudstack-mysql-1'
        # Failover SHOULD have been called
        rb._failover_mysql_gr_primary.assert_called_once_with(
            'cloudstack-mysql-1', '10.0.0.1'
        )

    @patch.object(_rebalancer_mod, "log")
    def test_no_mysql_migration_when_balanced(self, mock_log):
        rb = _make_rebalancer()

        current = {
            '10.0.0.1': ['cloudstack-mysql-1'],
            '10.0.0.2': ['cloudstack-mysql-2'],
            '10.0.0.3': ['cloudstack-mysql-3'],
        }
        optimal = {
            '10.0.0.1': ['mysql'],
            '10.0.0.2': ['mysql'],
            '10.0.0.3': ['mysql'],
        }

        rb._is_mysql_gr_primary = MagicMock(return_value=False)

        migrations = rb.plan_migrations(current, optimal)
        mysql_migrations = [m for m in migrations if 'mysql' in m['vm']]
        assert len(mysql_migrations) == 0

    @patch.object(_rebalancer_mod, "log")
    def test_mixed_migration_mysql_and_management(self, mock_log):
        """Both management (static) and mysql (dynamic) migrations planned."""
        rb = _make_rebalancer()

        current = {
            '10.0.0.1': [
                'cloudstack-management-1', 'cloudstack-management-2',
                'cloudstack-mysql-1', 'cloudstack-mysql-2', 'cloudstack-mysql-3',
            ],
            '10.0.0.2': [],
        }
        optimal = {
            '10.0.0.1': ['cloudstack-management-1', 'mysql', 'mysql'],
            '10.0.0.2': ['cloudstack-management-2', 'mysql'],
        }

        def fake_is_primary(vm_name, hypervisor_ip):
            return vm_name == 'cloudstack-mysql-1'

        rb._is_mysql_gr_primary = fake_is_primary
        rb._failover_mysql_gr_primary = MagicMock()

        migrations = rb.plan_migrations(current, optimal)

        mgmt_migrations = [m for m in migrations if 'management' in m['vm']]
        mysql_migrations = [m for m in migrations if 'mysql' in m['vm']]

        assert len(mgmt_migrations) == 1
        assert mgmt_migrations[0]['vm'] == 'cloudstack-management-2'

        assert len(mysql_migrations) == 1
        # Should pick a replica
        assert mysql_migrations[0]['vm'] in ('cloudstack-mysql-2', 'cloudstack-mysql-3')
        rb._failover_mysql_gr_primary.assert_not_called()
