# Feature: vm-health-monitor, Property 1: Missing VM detection is the set difference of plan minus distribution
"""
Property-based tests for VMHealthMonitor correctness properties.

Uses hypothesis to verify that _find_missing_vms correctly computes
the set difference of placement plan minus distribution, including
MySQL slot counting logic.
"""

import os
import sys
from unittest.mock import MagicMock

from hypothesis import given, settings, assume
from hypothesis import strategies as st

# Add vcontroller to sys.path so internal imports resolve
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))

# Clear cached src modules to get the vcontroller versions
for _k in list(sys.modules.keys()):
    if _k.startswith("src.") or _k == "src":
        sys.modules.pop(_k, None)

from src.vm_health_monitor import VMHealthMonitor


def _make_monitor(**overrides):
    """Create a VMHealthMonitor with all dependencies mocked."""
    kwargs = {
        "rebalancer": MagicMock(),
        "vm_lifecycle": MagicMock(),
        "provisioner": MagicMock(),
        "cluster_coordinator": MagicMock(),
        "local_ip": "10.0.0.1",
    }
    kwargs.update(overrides)
    return VMHealthMonitor(**kwargs)


# ---------------------------------------------------------------------------
# Hypothesis strategies
# ---------------------------------------------------------------------------

# Valid IPv4-like node IPs
node_ips = st.tuples(
    st.just(10),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=1, max_value=254),
).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}")

# Non-MySQL VM types with their name prefix
NON_MYSQL_TYPES = ["management", "haproxy"]



def non_mysql_vm_name(vm_type, index):
    """Build a concrete non-MySQL VM name."""
    return f"cloudstack-{vm_type}-{index}"


def mysql_vm_name(index):
    """Build a concrete MySQL VM name."""
    return f"cloudstack-mysql-{index}"


@st.composite
def placement_and_distribution(draw):
    """Generate a random placement plan and distribution.

    The placement plan maps node IPs to lists of VM names, where MySQL
    slots use the generic 'mysql' token and non-MySQL VMs use concrete
    names like 'cloudstack-management-1'.

    The distribution maps node IPs to lists of concrete VM names
    (including concrete MySQL names like 'cloudstack-mysql-2').

    Returns (placement, distribution, nodes) where nodes is the list of
    unique node IPs used.
    """
    # Generate 1-3 unique node IPs
    num_nodes = draw(st.integers(min_value=1, max_value=3))
    nodes = draw(
        st.lists(node_ips, min_size=num_nodes, max_size=num_nodes, unique=True)
    )

    # Decide how many non-MySQL VMs of each type exist in the plan (0-3 each)
    num_management = draw(st.integers(min_value=0, max_value=3))
    num_haproxy = draw(st.integers(min_value=0, max_value=2))
    num_mysql_slots = draw(st.integers(min_value=0, max_value=3))

    # Build the full set of planned non-MySQL VM names
    all_planned_non_mysql = []
    for i in range(1, num_management + 1):
        all_planned_non_mysql.append(non_mysql_vm_name("management", i))
    for i in range(1, num_haproxy + 1):
        all_planned_non_mysql.append(non_mysql_vm_name("haproxy", i))

    # Distribute non-MySQL VMs across nodes in the placement plan
    placement = {node: [] for node in nodes}
    for vm in all_planned_non_mysql:
        target = draw(st.sampled_from(nodes))
        placement[target].append(vm)

    # Distribute MySQL slots across nodes in the placement plan
    for _ in range(num_mysql_slots):
        target = draw(st.sampled_from(nodes))
        placement[target].append("mysql")

    # Build the full expected set of MySQL VM names
    all_expected_mysql = {mysql_vm_name(i) for i in range(1, num_mysql_slots + 1)}

    # Decide which non-MySQL VMs actually exist in the distribution
    # Each planned non-MySQL VM has a chance of being present or absent
    existing_non_mysql = set()
    for vm in all_planned_non_mysql:
        if draw(st.booleans()):
            existing_non_mysql.add(vm)

    # Decide which MySQL VMs actually exist in the distribution
    existing_mysql = set()
    for vm in all_expected_mysql:
        if draw(st.booleans()):
            existing_mysql.add(vm)

    # Build the distribution: spread existing VMs across nodes
    distribution = {node: [] for node in nodes}
    for vm in existing_non_mysql:
        target = draw(st.sampled_from(nodes))
        distribution[target].append(vm)
    for vm in existing_mysql:
        target = draw(st.sampled_from(nodes))
        distribution[target].append(vm)

    return placement, distribution, nodes, all_planned_non_mysql, num_mysql_slots, existing_non_mysql, existing_mysql


# ---------------------------------------------------------------------------
# Property 1: Missing VM detection is the set difference of plan minus distribution
# Feature: vm-health-monitor, Property 1: Missing VM detection is the set difference of plan minus distribution
# ---------------------------------------------------------------------------


@given(data=placement_and_distribution())
@settings(max_examples=200)
def test_property_1_missing_vm_detection_is_set_difference(data):
    """
    **Validates: Requirements 2.3**

    For any placement plan and distribution, the set of missing VMs
    identified by _find_missing_vms equals the set difference of
    planned VMs minus existing VMs. For MySQL slots, the expected set
    is cloudstack-mysql-1..N (where N = total mysql slots in plan), and
    missing MySQL VMs are those absent cluster-wide.
    """
    placement, distribution, nodes, all_planned_non_mysql, num_mysql_slots, existing_non_mysql, existing_mysql = data

    monitor = _make_monitor()
    result = monitor._find_missing_vms(distribution, placement)

    # -- Verify non-MySQL missing VMs --
    # Expected missing non-MySQL = planned set minus existing set
    expected_missing_non_mysql = set(all_planned_non_mysql) - existing_non_mysql

    result_non_mysql_names = {
        r["vm_name"] for r in result if r["vm_type"] != "mysql"
    }
    assert result_non_mysql_names == expected_missing_non_mysql, (
        f"Non-MySQL mismatch:\n"
        f"  expected missing: {sorted(expected_missing_non_mysql)}\n"
        f"  got:              {sorted(result_non_mysql_names)}"
    )

    # -- Verify MySQL missing VMs --
    # Full expected MySQL set = cloudstack-mysql-1..N
    all_expected_mysql = {mysql_vm_name(i) for i in range(1, num_mysql_slots + 1)}
    expected_missing_mysql = all_expected_mysql - existing_mysql

    result_mysql_names = {
        r["vm_name"] for r in result if r["vm_type"] == "mysql"
    }
    assert result_mysql_names == expected_missing_mysql, (
        f"MySQL mismatch:\n"
        f"  expected missing: {sorted(expected_missing_mysql)}\n"
        f"  got:              {sorted(result_mysql_names)}"
    )

    # -- Verify each result record has correct structure --
    for r in result:
        assert "vm_name" in r
        assert "vm_type" in r
        assert "index" in r
        assert "target_node" in r
        assert r["target_node"] in nodes, (
            f"target_node {r['target_node']} not in nodes {nodes}"
        )
        # Verify vm_type and index are consistent with vm_name
        expected_type, expected_index = monitor._parse_vm_name(r["vm_name"])
        assert r["vm_type"] == expected_type
        assert r["index"] == expected_index

    # -- Verify total count --
    expected_total = len(expected_missing_non_mysql) + len(expected_missing_mysql)
    assert len(result) == expected_total, (
        f"Total count mismatch: expected {expected_total}, got {len(result)}"
    )


# ---------------------------------------------------------------------------
# Hypothesis strategies for Property 2
# ---------------------------------------------------------------------------

# Valid VM types for provisioning dispatch
vm_types = st.sampled_from(["management", "mysql", "haproxy"])

# VM indices (1-based, realistic range)
vm_indices = st.integers(min_value=1, max_value=5)


@st.composite
def missing_vm_record(draw):
    """Generate a random MissingVM record with a valid vm_type."""
    vm_type = draw(vm_types)
    index = draw(vm_indices)
    vm_name = f"cloudstack-{vm_type}-{index}"
    target_node = draw(node_ips)
    return {
        "vm_name": vm_name,
        "vm_type": vm_type,
        "index": index,
        "target_node": target_node,
    }


# ---------------------------------------------------------------------------
# Property 2: Provisioning dispatch matches VM type
# Feature: vm-health-monitor, Property 2: Provisioning dispatch matches VM type
# ---------------------------------------------------------------------------


@given(missing=missing_vm_record())
@settings(max_examples=200)
def test_property_2_provisioning_dispatch_matches_vm_type(missing):
    """
    **Validates: Requirements 3.1, 3.2, 3.3**

    For any missing VM record with a valid vm_type in
    {'management', 'mysql', 'haproxy'}, calling _recover_vm() must invoke
    exactly the corresponding VMLifecycle provisioning method and none of
    the other two.
    """
    vm_lifecycle = MagicMock()
    # Make all provisioning methods return True so _recover_vm proceeds
    vm_lifecycle.provision_management_server.return_value = True
    vm_lifecycle.provision_mysql_server_ha.return_value = True
    vm_lifecycle.provision_haproxy_server.return_value = True

    rebalancer = MagicMock()
    rebalancer.migrate_vm.return_value = True

    provisioner = MagicMock()
    provisioner.wait_for_vm_ready.return_value = True

    monitor = _make_monitor(
        vm_lifecycle=vm_lifecycle,
        rebalancer=rebalancer,
        provisioner=provisioner,
    )

    # Build a config dict with ha_mysql_ips for MySQL dispatch
    config = {
        "ha_mysql_ips": ["10.0.1.1", "10.0.1.2", "10.0.1.3", "10.0.1.4", "10.0.1.5"],
    }

    monitor._recover_vm(missing, config)

    vm_type = missing["vm_type"]

    if vm_type == "management":
        vm_lifecycle.provision_management_server.assert_called_once()
        vm_lifecycle.provision_mysql_server_ha.assert_not_called()
        vm_lifecycle.provision_haproxy_server.assert_not_called()
    elif vm_type == "mysql":
        vm_lifecycle.provision_management_server.assert_not_called()
        vm_lifecycle.provision_mysql_server_ha.assert_called_once()
        vm_lifecycle.provision_haproxy_server.assert_not_called()
    elif vm_type == "haproxy":
        vm_lifecycle.provision_management_server.assert_not_called()
        vm_lifecycle.provision_mysql_server_ha.assert_not_called()
        vm_lifecycle.provision_haproxy_server.assert_called_once()


# ---------------------------------------------------------------------------
# Property 3: Migration is performed if and only if target differs from coordinator
# Feature: vm-health-monitor, Property 3: Migration is performed if and only if target differs from coordinator
# ---------------------------------------------------------------------------


@given(
    local_ip=node_ips,
    missing=missing_vm_record(),
    force_same=st.booleans(),
)
@settings(max_examples=200)
def test_property_3_migration_iff_target_differs_from_coordinator(local_ip, missing, force_same):
    """
    **Validates: Requirements 4.1, 4.2**

    For any successfully provisioned missing VM, migrate_vm is called
    if and only if target_node differs from the coordinator's local_ip.
    When target equals coordinator, no migration call should occur.
    """
    # When force_same is True, set target_node == local_ip to ensure
    # we cover the "same node" branch frequently.
    if force_same:
        missing = {**missing, "target_node": local_ip}

    vm_lifecycle = MagicMock()
    vm_lifecycle.provision_management_server.return_value = True
    vm_lifecycle.provision_mysql_server_ha.return_value = True
    vm_lifecycle.provision_haproxy_server.return_value = True

    rebalancer = MagicMock()
    rebalancer.migrate_vm.return_value = True

    provisioner = MagicMock()
    provisioner.wait_for_vm_ready.return_value = True

    monitor = _make_monitor(
        local_ip=local_ip,
        vm_lifecycle=vm_lifecycle,
        rebalancer=rebalancer,
        provisioner=provisioner,
    )

    config = {
        "ha_mysql_ips": ["10.0.1.1", "10.0.1.2", "10.0.1.3", "10.0.1.4", "10.0.1.5"],
    }

    monitor._recover_vm(missing, config)

    target_node = missing["target_node"]

    if target_node != local_ip:
        # Migration MUST be called (Req 4.1)
        rebalancer.migrate_vm.assert_called_once_with(
            missing["vm_name"], local_ip, target_node,
        )
    else:
        # Migration MUST NOT be called (Req 4.2)
        rebalancer.migrate_vm.assert_not_called()


# ---------------------------------------------------------------------------
# Property 4: Operation lock is always released after recovery
# Feature: vm-health-monitor, Property 4: Operation lock is always released after recovery
# ---------------------------------------------------------------------------

import src.vm_health_monitor as _vm_health_monitor_mod
from unittest.mock import patch, call


# Possible outcomes for a VM recovery attempt
RECOVERY_OUTCOMES = st.sampled_from(["success", "fail", "exception"])


@st.composite
def recovery_scenario(draw):
    """Generate a random set of 1-5 missing VMs with random outcomes.

    Returns (missing_vms, outcomes) where outcomes maps vm_name to one of
    'success', 'fail', or 'exception'.
    """
    vm_types_list = ["management", "mysql", "haproxy"]
    num_vms = draw(st.integers(min_value=1, max_value=5))
    missing_vms = []
    outcomes = {}
    for i in range(num_vms):
        vm_type = draw(st.sampled_from(vm_types_list))
        index = i + 1
        vm_name = f"cloudstack-{vm_type}-{index}"
        target_node = draw(node_ips)
        missing_vms.append({
            "vm_name": vm_name,
            "vm_type": vm_type,
            "index": index,
            "target_node": target_node,
        })
        outcomes[vm_name] = draw(RECOVERY_OUTCOMES)
    return missing_vms, outcomes


@given(data=recovery_scenario())
@settings(max_examples=200)
def test_property_4_lock_always_released_after_recovery(data):
    """
    **Validates: Requirements 5.1, 5.2**

    For any recovery cycle where the operation lock is successfully acquired,
    release_operation_lock is called exactly once regardless of whether
    individual VM recoveries succeed, fail, or raise exceptions.
    """
    missing_vms, outcomes = data

    # Build mocks
    cluster_coordinator = MagicMock()
    cluster_coordinator.get_vcontroller_nodes.return_value = ["10.0.0.1", "10.0.0.2"]
    cluster_coordinator.acquire_operation_lock.return_value = True

    rebalancer = MagicMock()
    # Distribution: empty (all VMs missing)
    rebalancer.get_vm_distribution.return_value = {
        "10.0.0.1": [],
        "10.0.0.2": [],
    }

    # Build placement plan from missing VMs so _find_missing_vms returns them
    placement = {"10.0.0.1": [], "10.0.0.2": []}
    for mv in missing_vms:
        target = mv["target_node"]
        # Ensure target is one of our known nodes for placement
        node_key = "10.0.0.1"
        if mv["vm_type"] == "mysql":
            placement[node_key].append("mysql")
        else:
            placement[node_key].append(mv["vm_name"])
    rebalancer.calculate_optimal_placement.return_value = placement

    vm_lifecycle = MagicMock()
    provisioner = MagicMock()
    provisioner.wait_for_vm_ready.return_value = True

    rebalancer.migrate_vm.return_value = True

    # Wire up provisioning outcomes based on the random scenario
    def make_provision_side_effect(method_mock, vm_type_filter):
        """Create a side effect that applies the random outcome for each call."""
        call_count = [0]
        matching_vms = [mv for mv in missing_vms if mv["vm_type"] == vm_type_filter]

        def side_effect(*args, **kwargs):
            idx = call_count[0]
            call_count[0] += 1
            if idx < len(matching_vms):
                outcome = outcomes[matching_vms[idx]["vm_name"]]
            else:
                return True
            if outcome == "success":
                return True
            elif outcome == "fail":
                return False
            else:  # exception
                raise RuntimeError(f"Simulated provisioning error for {vm_type_filter}")
        return side_effect

    vm_lifecycle.provision_management_server.side_effect = make_provision_side_effect(
        vm_lifecycle.provision_management_server, "management"
    )
    vm_lifecycle.provision_mysql_server_ha.side_effect = make_provision_side_effect(
        vm_lifecycle.provision_mysql_server_ha, "mysql"
    )
    vm_lifecycle.provision_haproxy_server.side_effect = make_provision_side_effect(
        vm_lifecycle.provision_haproxy_server, "haproxy"
    )

    monitor = _make_monitor(
        rebalancer=rebalancer,
        vm_lifecycle=vm_lifecycle,
        provisioner=provisioner,
        cluster_coordinator=cluster_coordinator,
        local_ip="10.0.0.1",
    )

    config = {
        "ha_mysql_ips": ["10.0.1.1", "10.0.1.2", "10.0.1.3", "10.0.1.4", "10.0.1.5"],
    }

    with patch.object(_vm_health_monitor_mod, "load_config", return_value=config):
        monitor._run_health_check()

    # The lock must always be released exactly once (Req 5.2)
    cluster_coordinator.acquire_operation_lock.assert_called_once()
    cluster_coordinator.release_operation_lock.assert_called_once_with("vm_health_recovery")


# ---------------------------------------------------------------------------
# Property 5: MySQL VM index correctly maps to ha_mysql_ips entry
# Feature: vm-health-monitor, Property 5: MySQL VM index correctly maps to ha_mysql_ips entry
# ---------------------------------------------------------------------------


@st.composite
def mysql_ip_mapping_scenario(draw):
    """Generate a random ha_mysql_ips list of length 3 and a MySQL VM index 1-3.

    Returns (ha_mysql_ips, mysql_index) where mysql_index is 1-based.
    """
    ha_mysql_ips = draw(
        st.lists(node_ips, min_size=3, max_size=3, unique=True)
    )
    mysql_index = draw(st.integers(min_value=1, max_value=3))
    return ha_mysql_ips, mysql_index


@given(scenario=mysql_ip_mapping_scenario())
@settings(max_examples=200)
def test_property_5_mysql_ip_mapping(scenario):
    """
    **Validates: Requirements 7.1**

    For any HA config with ha_mysql_ips list of length 3 and any missing
    MySQL VM with index i (1-3), the config passed to
    provision_mysql_server_ha must contain mysql_ip == ha_mysql_ips[i-1].
    The index extracted from cloudstack-mysql-{i} must correctly map to the
    0-based list index.
    """
    ha_mysql_ips, mysql_index = scenario

    vm_lifecycle = MagicMock()
    vm_lifecycle.provision_mysql_server_ha.return_value = True

    rebalancer = MagicMock()
    rebalancer.migrate_vm.return_value = True

    provisioner = MagicMock()
    provisioner.wait_for_vm_ready.return_value = True

    monitor = _make_monitor(
        vm_lifecycle=vm_lifecycle,
        rebalancer=rebalancer,
        provisioner=provisioner,
    )

    missing = {
        "vm_name": f"cloudstack-mysql-{mysql_index}",
        "vm_type": "mysql",
        "index": mysql_index,
        "target_node": "10.99.99.99",
    }

    config = {"ha_mysql_ips": ha_mysql_ips}

    monitor._recover_vm(missing, config)

    # provision_mysql_server_ha must have been called exactly once
    vm_lifecycle.provision_mysql_server_ha.assert_called_once()

    # Extract the config_copy that was passed as the first positional arg
    call_args = vm_lifecycle.provision_mysql_server_ha.call_args
    config_copy = call_args[0][0]

    # The mysql_ip in the config copy must equal ha_mysql_ips[index - 1]
    assert config_copy["mysql_ip"] == ha_mysql_ips[mysql_index - 1], (
        f"Expected mysql_ip={ha_mysql_ips[mysql_index - 1]} for index={mysql_index}, "
        f"but got mysql_ip={config_copy.get('mysql_ip')}"
    )


# ---------------------------------------------------------------------------
# Property 6: MySQL VMs are recovered sequentially
# Feature: vm-health-monitor, Property 6: MySQL VMs are recovered sequentially
# ---------------------------------------------------------------------------


@st.composite
def mysql_sequential_scenario(draw):
    """Generate a list of 2-3 missing MySQL VMs with indices from 1-3.

    Returns a sorted list of unique MySQL VM indices (1-based).
    """
    num_missing = draw(st.integers(min_value=2, max_value=3))
    indices = draw(
        st.lists(
            st.integers(min_value=1, max_value=3),
            min_size=num_missing,
            max_size=num_missing,
            unique=True,
        )
    )
    return sorted(indices)


@given(mysql_indices=mysql_sequential_scenario())
@settings(max_examples=200)
def test_property_6_mysql_vms_recovered_sequentially(mysql_indices):
    """
    **Validates: Requirements 7.3**

    For any set of 2-3 missing MySQL VMs, the recovery operations must
    execute sequentially — provision_mysql_server_ha is called once per
    missing MySQL VM and the calls appear in call_args_list in the same
    order as the missing VMs list, confirming no reordering or overlap.
    """
    ha_mysql_ips = ["10.0.1.1", "10.0.1.2", "10.0.1.3"]

    # Determine which MySQL VMs already exist (not missing)
    all_indices = {1, 2, 3}
    existing_indices = all_indices - set(mysql_indices)
    existing_mysql_vms = [f"cloudstack-mysql-{i}" for i in sorted(existing_indices)]

    # Set up mocks — single node to avoid unreachable-node safety check
    cluster_coordinator = MagicMock()
    cluster_coordinator.get_vcontroller_nodes.return_value = ["10.0.0.1"]
    cluster_coordinator.acquire_operation_lock.return_value = True

    rebalancer = MagicMock()
    # Distribution: only the non-missing MySQL VMs exist on the coordinator
    rebalancer.get_vm_distribution.return_value = {
        "10.0.0.1": existing_mysql_vms,
    }
    # Placement: 3 mysql slots on the coordinator
    rebalancer.calculate_optimal_placement.return_value = {
        "10.0.0.1": ["mysql"] * 3,
    }
    rebalancer.migrate_vm.return_value = True

    vm_lifecycle = MagicMock()
    vm_lifecycle.provision_management_server.return_value = True
    vm_lifecycle.provision_mysql_server_ha.return_value = True
    vm_lifecycle.provision_haproxy_server.return_value = True

    provisioner = MagicMock()
    provisioner.wait_for_vm_ready.return_value = True

    monitor = _make_monitor(
        rebalancer=rebalancer,
        vm_lifecycle=vm_lifecycle,
        provisioner=provisioner,
        cluster_coordinator=cluster_coordinator,
        local_ip="10.0.0.1",
    )
    # Mark monitor as running so _run_health_check doesn't abort the loop
    monitor._running = True

    config = {"ha_mysql_ips": ha_mysql_ips}

    with patch.object(_vm_health_monitor_mod, "load_config", return_value=config):
        monitor._run_health_check()

    # Verify provision_mysql_server_ha was called exactly len(mysql_indices) times
    assert vm_lifecycle.provision_mysql_server_ha.call_count == len(mysql_indices), (
        f"Expected {len(mysql_indices)} provision calls, "
        f"got {vm_lifecycle.provision_mysql_server_ha.call_count}"
    )

    # Verify calls happened in the order of the missing VMs list (sequential).
    # Extract the index from each call's positional args: (config_copy, vm_name, index)
    actual_indices = []
    for c in vm_lifecycle.provision_mysql_server_ha.call_args_list:
        # call_args: (config_copy, vm_name, index)
        call_index = c[0][2]  # third positional arg is the index
        actual_indices.append(call_index)

    assert actual_indices == mysql_indices, (
        f"MySQL VMs not recovered in sequential order.\n"
        f"  Expected order: {mysql_indices}\n"
        f"  Actual order:   {actual_indices}"
    )

    # Verify each call used the correct mysql_ip from ha_mysql_ips
    for i, c in enumerate(vm_lifecycle.provision_mysql_server_ha.call_args_list):
        config_copy = c[0][0]
        expected_ip = ha_mysql_ips[mysql_indices[i] - 1]
        assert config_copy.get("mysql_ip") == expected_ip, (
            f"Call {i}: expected mysql_ip={expected_ip}, "
            f"got {config_copy.get('mysql_ip')}"
        )
