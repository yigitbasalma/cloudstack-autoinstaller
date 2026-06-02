# Feature: ha-config-sync, Property 3: Config version determinism
# Feature: ha-config-sync, Property 4: Config version sensitivity
# Feature: ha-config-sync, Property 8: HA activation config transform correctness
# Feature: ha-config-sync, Property 9: HA deactivation config transform correctness
# Feature: ha-config-sync, Property 10: HA activate-then-deactivate round-trip
"""
Property-based tests for HA config sync utilities:
  - Config version determinism and sensitivity
  - HA activation / deactivation config transforms
  - Activate-then-deactivate round-trip

Validates: Requirements 9.1, 9.2, 9.3, 8.1, 8.3, 1.3
"""

import copy
import sys
import os

from hypothesis import given, settings, assume
from hypothesis import strategies as st

# Add vcontroller to path and clear cached src modules to avoid
# namespace collision with tui/src when running the full test suite.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))
for _k in list(sys.modules.keys()):
    if _k.startswith("src.") or _k == "src":
        sys.modules.pop(_k, None)

from src.ha_config_sync import (
    compute_config_version,
    apply_ha_activation,
    apply_ha_deactivation,
)

# ---------------------------------------------------------------------------
# Hypothesis strategies
# ---------------------------------------------------------------------------

# Generate valid IPv4 addresses
ipv4_address = st.tuples(
    st.integers(min_value=1, max_value=254),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=1, max_value=254),
).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}")

# List of 1-5 IP addresses (for ha_mgmt_ips, ha_mysql_ips, ha_haproxy_ips)
ip_list = st.lists(ipv4_address, min_size=1, max_size=5)

# A full HA config dict with ha_mode=True
ha_config_active = st.fixed_dictionaries({
    "ha_mode": st.just(True),
    "ha_vip": ipv4_address,
    "ha_mgmt_ips": ip_list,
    "ha_mysql_ips": ip_list,
    "ha_haproxy_ips": ip_list,
})

# A full HA config dict with ha_mode as either True or False
ha_config_any = st.fixed_dictionaries({
    "ha_mode": st.booleans(),
    "ha_vip": st.one_of(ipv4_address, st.just("")),
    "ha_mgmt_ips": st.one_of(ip_list, st.just([])),
    "ha_mysql_ips": st.one_of(ip_list, st.just([])),
    "ha_haproxy_ips": st.one_of(ip_list, st.just([])),
})

# Safe text for extra config keys that a follower might have
safe_text = st.text(
    alphabet=st.characters(whitelist_categories=("L", "N"), max_codepoint=127),
    min_size=1,
    max_size=30,
)

# A follower local config with some pre-existing keys
follower_config = st.fixed_dictionaries(
    {
        "mgmt_server": ipv4_address,
        "host_ip": ipv4_address,
        "is_master": st.just(False),
    },
    optional={
        "cluster_name": safe_text,
        "storage_backend": safe_text,
    },
)


# ---------------------------------------------------------------------------
# Property 3: Config version determinism (idempotence)
# ---------------------------------------------------------------------------


@given(config=ha_config_any)
@settings(max_examples=100)
def test_property3_config_version_determinism(config):
    """
    Feature: ha-config-sync, Property 3: Config version determinism

    **Validates: Requirements 9.1, 9.3**

    For any HA config dict, calling compute_config_version() twice with
    the same input produces identical output.  Additionally, computing
    the version from a dict with keys in any order produces the same result.
    """
    version_a = compute_config_version(config)
    version_b = compute_config_version(config)
    assert version_a == version_b, "Same input must produce same version"

    # Reverse key order and verify same result
    reversed_config = dict(reversed(list(config.items())))
    version_c = compute_config_version(reversed_config)
    assert version_a == version_c, "Key order must not affect version"

    # Verify it's a non-empty hex string (SHA-256 = 64 hex chars)
    assert len(version_a) == 64
    assert all(c in "0123456789abcdef" for c in version_a)


# ---------------------------------------------------------------------------
# Property 4: Config version sensitivity
# ---------------------------------------------------------------------------

# Strategy: two HA configs that differ in exactly one field
_HA_FIELDS = ("ha_mode", "ha_vip", "ha_mgmt_ips", "ha_mysql_ips", "ha_haproxy_ips")


@given(config=ha_config_any, field_idx=st.integers(min_value=0, max_value=4))
@settings(max_examples=100)
def test_property4_config_version_sensitivity(config, field_idx):
    """
    Feature: ha-config-sync, Property 4: Config version sensitivity

    **Validates: Requirements 1.3, 9.2**

    For any two HA config dicts that differ in at least one HA field,
    compute_config_version() produces different output.
    """
    field = _HA_FIELDS[field_idx]
    mutated = copy.deepcopy(config)

    # Mutate the chosen field to a definitely-different value
    if field == "ha_mode":
        mutated["ha_mode"] = not config["ha_mode"]
    elif field == "ha_vip":
        mutated["ha_vip"] = config["ha_vip"] + ".changed" if config["ha_vip"] else "10.0.0.99"
    else:
        # For list fields, append an extra IP to guarantee difference
        current = list(config[field])
        current.append("99.99.99.99")
        mutated[field] = current

    version_original = compute_config_version(config)
    version_mutated = compute_config_version(mutated)
    assert version_original != version_mutated, (
        f"Changing field '{field}' must produce a different config version"
    )


# ---------------------------------------------------------------------------
# Property 8: HA activation config transform correctness
# ---------------------------------------------------------------------------


@given(local=follower_config, ha=ha_config_active)
@settings(max_examples=100)
def test_property8_ha_activation_transform_correctness(local, ha):
    """
    Feature: ha-config-sync, Property 8: HA activation config transform correctness

    **Validates: Requirements 8.1**

    For any valid HA config (ha_mode=True) and any existing follower config,
    applying the HA activation transform results in a local config where
    ha_mode is True, ha_vip equals the received VIP, ha_mgmt_ips/ha_mysql_ips/
    ha_haproxy_ips match the received values, and mgmt_server equals the VIP.
    """
    local_copy = copy.deepcopy(local)
    result = apply_ha_activation(local_copy, ha)

    assert result["ha_mode"] is True
    assert result["ha_vip"] == ha["ha_vip"]
    assert result["ha_mgmt_ips"] == ha["ha_mgmt_ips"]
    assert result["ha_mysql_ips"] == ha["ha_mysql_ips"]
    assert result["ha_haproxy_ips"] == ha["ha_haproxy_ips"]
    assert result["mgmt_server"] == ha["ha_vip"]

    # Pre-existing keys that are not HA fields must be preserved
    for key in ("host_ip", "is_master"):
        assert result[key] == local[key], f"Pre-existing key '{key}' must be preserved"


# ---------------------------------------------------------------------------
# Property 9: HA deactivation config transform correctness
# ---------------------------------------------------------------------------


@given(local=follower_config, ha=ha_config_active, coordinator_ip=ipv4_address)
@settings(max_examples=100)
def test_property9_ha_deactivation_transform_correctness(local, ha, coordinator_ip):
    """
    Feature: ha-config-sync, Property 9: HA deactivation config transform correctness

    **Validates: Requirements 8.3**

    For any follower config that was previously HA-activated, applying the
    HA deactivation transform with a given coordinator_ip results in a local
    config where ha_mode is False, ha_vip/ha_mgmt_ips/ha_mysql_ips/
    ha_haproxy_ips are absent, and mgmt_server equals the coordinator_ip.
    """
    # First activate so the config has HA fields
    activated = apply_ha_activation(copy.deepcopy(local), ha)
    # Then deactivate
    result = apply_ha_deactivation(activated, coordinator_ip)

    assert result["ha_mode"] is False
    assert "ha_vip" not in result
    assert "ha_mgmt_ips" not in result
    assert "ha_mysql_ips" not in result
    assert "ha_haproxy_ips" not in result
    assert result["mgmt_server"] == coordinator_ip

    # Pre-existing keys must be preserved
    for key in ("host_ip", "is_master"):
        assert result[key] == local[key], f"Pre-existing key '{key}' must be preserved"


# ---------------------------------------------------------------------------
# Property 10: HA activate-then-deactivate round-trip
# ---------------------------------------------------------------------------


@given(local=follower_config, ha=ha_config_active)
@settings(max_examples=100)
def test_property10_activate_then_deactivate_round_trip(local, ha):
    """
    Feature: ha-config-sync, Property 10: HA activate-then-deactivate round-trip

    **Validates: Requirements 8.1, 8.3**

    For any original follower config and valid HA config, applying HA
    activation followed by HA deactivation (with the original coordinator IP)
    restores ha_mode to False, removes all HA fields, and restores
    mgmt_server to the original coordinator IP.
    """
    original_mgmt_server = local["mgmt_server"]
    local_copy = copy.deepcopy(local)

    # Activate
    activated = apply_ha_activation(local_copy, ha)
    # Deactivate with original coordinator IP
    result = apply_ha_deactivation(activated, original_mgmt_server)

    # ha_mode must be False
    assert result["ha_mode"] is False
    # All HA fields must be removed
    assert "ha_vip" not in result
    assert "ha_mgmt_ips" not in result
    assert "ha_mysql_ips" not in result
    assert "ha_haproxy_ips" not in result
    # mgmt_server must be restored to original
    assert result["mgmt_server"] == original_mgmt_server

    # All non-HA keys from original config must be preserved
    for key in local:
        if key not in ("ha_mode", "ha_vip", "ha_mgmt_ips", "ha_mysql_ips",
                        "ha_haproxy_ips", "mgmt_server"):
            assert result[key] == local[key], (
                f"Non-HA key '{key}' must survive round-trip"
            )


# ---------------------------------------------------------------------------
# Property 5: VM Placement Registry persist/load round-trip
# ---------------------------------------------------------------------------

import tempfile
from src.vm_placement_registry import VMPlacementRegistry

# Strategy: generate a list of unique VM placement entries
vm_name_strategy = st.text(
    alphabet=st.characters(whitelist_categories=("L", "N"), min_codepoint=ord("a"), max_codepoint=ord("z")),
    min_size=1,
    max_size=30,
)

role_strategy = st.sampled_from(["management", "mysql", "haproxy"])

vm_placement_entry = st.tuples(vm_name_strategy, role_strategy, ipv4_address)

# List of placement entries with unique vm_names (dict keyed by vm_name keeps last)
vm_placement_entries = st.lists(
    vm_placement_entry,
    min_size=0,
    max_size=20,
).map(lambda entries: list({name: (name, role, ip) for name, role, ip in entries}.values()))


@given(entries=vm_placement_entries)
@settings(max_examples=100)
def test_property5_vm_placement_registry_round_trip(entries):
    """
    Feature: ha-config-sync, Property 5: VM Placement Registry persist/load round-trip

    **Validates: Requirements 3.1, 3.2, 3.3, 3.5, 3.6**

    For any set of VM placement entries (vm_name, role, host_ip), recording
    them in a VMPlacementRegistry, persisting to disk, then loading into a
    new VMPlacementRegistry instance produces an identical set of entries.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        placement_file = os.path.join(tmpdir, "vm-placement.json")

        # Create registry and record all entries
        registry = VMPlacementRegistry(placement_file=placement_file)
        for vm_name, role, host_ip in entries:
            registry.record_placement(vm_name, role, host_ip)

        # Persist is called automatically by record_placement, but call
        # explicitly to be sure
        registry.persist()

        # Load into a brand-new registry instance
        loaded_registry = VMPlacementRegistry(placement_file=placement_file)

        # Get placements from both registries
        original_placements = registry.get_all_placements()
        loaded_placements = loaded_registry.get_all_placements()

        # Sort for deterministic comparison
        key_fn = lambda p: p["vm_name"]
        original_sorted = sorted(original_placements, key=key_fn)
        loaded_sorted = sorted(loaded_placements, key=key_fn)

        assert len(original_sorted) == len(loaded_sorted), (
            f"Entry count mismatch: {len(original_sorted)} vs {len(loaded_sorted)}"
        )

        for orig, loaded in zip(original_sorted, loaded_sorted):
            assert orig["vm_name"] == loaded["vm_name"], (
                f"vm_name mismatch: {orig['vm_name']} vs {loaded['vm_name']}"
            )
            assert orig["role"] == loaded["role"], (
                f"role mismatch for {orig['vm_name']}: {orig['role']} vs {loaded['role']}"
            )
            assert orig["host_ip"] == loaded["host_ip"], (
                f"host_ip mismatch for {orig['vm_name']}: {orig['host_ip']} vs {loaded['host_ip']}"
            )

        # Also verify count matches the deduplicated input entries
        assert len(loaded_sorted) == len(entries), (
            f"Expected {len(entries)} entries, got {len(loaded_sorted)}"
        )


# ---------------------------------------------------------------------------
# Property 1: HA status response contains required fields
# Property 2: HA config response contains required fields and values match source
# Property 6: VM placement endpoint returns all registered entries
# Property 7: Follower nodes endpoint returns all registered nodes
# ---------------------------------------------------------------------------

from unittest.mock import patch, MagicMock
from src.cluster_api import ClusterAPI
import src.cluster_api as _cluster_api_module


# Strategy: a config dict that load_config() would return, with HA fields
# ha_mode can be True or False
coordinator_config = st.fixed_dictionaries({
    "ha_mode": st.booleans(),
    "ha_vip": ipv4_address,
    "ha_mgmt_ips": ip_list,
    "ha_mysql_ips": ip_list,
    "ha_haproxy_ips": ip_list,
    "host_ip": ipv4_address,
    "cluster_name": safe_text,
})

# Strategy: unique list of follower node IPs
unique_ip_list = st.lists(
    ipv4_address,
    min_size=0,
    max_size=10,
    unique=True,
)


# ---------------------------------------------------------------------------
# Property 1: HA status response contains required fields
# ---------------------------------------------------------------------------


@given(config=coordinator_config)
@settings(max_examples=100)
def test_property1_ha_status_response_contains_required_fields(config):
    """
    Feature: ha-config-sync, Property 1: HA status response contains required fields

    **Validates: Requirements 1.1, 1.2**

    For any valid coordinator config (with or without HA mode enabled), the
    _build_ha_status_response() function returns a dict containing exactly
    the keys ha_mode, ha_vip, and config_version, where ha_mode is a bool,
    ha_vip is a string, and config_version is a non-empty string.
    """
    api = ClusterAPI.__new__(ClusterAPI)

    with patch.object(_cluster_api_module, "load_config", return_value=config):
        result = api._build_ha_status_response()

    # Must contain exactly these three keys
    assert set(result.keys()) == {"ha_mode", "ha_vip", "config_version"}

    # Type checks
    assert isinstance(result["ha_mode"], bool)
    assert isinstance(result["ha_vip"], str)
    assert isinstance(result["config_version"], str)
    assert len(result["config_version"]) == 64  # SHA-256 hex digest

    # ha_mode must match source
    assert result["ha_mode"] == bool(config.get("ha_mode", False))

    # When ha_mode is False, ha_vip must be empty string
    if not result["ha_mode"]:
        assert result["ha_vip"] == ""
    else:
        assert result["ha_vip"] == config.get("ha_vip", "")

    # config_version must match compute_config_version on the same config
    expected_version = compute_config_version(config)
    assert result["config_version"] == expected_version


# ---------------------------------------------------------------------------
# Property 2: HA config response contains required fields and values match source
# ---------------------------------------------------------------------------


@given(config=coordinator_config)
@settings(max_examples=100)
def test_property2_ha_config_response_contains_required_fields_and_values_match(config):
    """
    Feature: ha-config-sync, Property 2: HA config response contains required fields and values match source

    **Validates: Requirements 2.1, 2.2**

    For any valid coordinator config with HA fields, the
    _build_ha_config_response() function returns a dict containing
    ha_mode, ha_vip, ha_mgmt_ips, ha_mysql_ips, ha_haproxy_ips, and
    config_version, where each field's value matches the corresponding
    value from the source config.
    """
    api = ClusterAPI.__new__(ClusterAPI)

    with patch.object(_cluster_api_module, "load_config", return_value=config):
        result = api._build_ha_config_response()

    # Must contain exactly these six keys
    assert set(result.keys()) == {
        "ha_mode", "ha_vip", "ha_mgmt_ips", "ha_mysql_ips",
        "ha_haproxy_ips", "config_version",
    }

    # Type checks
    assert isinstance(result["ha_mode"], bool)
    assert isinstance(result["ha_vip"], str)
    assert isinstance(result["ha_mgmt_ips"], list)
    assert isinstance(result["ha_mysql_ips"], list)
    assert isinstance(result["ha_haproxy_ips"], list)
    assert isinstance(result["config_version"], str)
    assert len(result["config_version"]) == 64

    ha_mode = bool(config.get("ha_mode", False))
    assert result["ha_mode"] == ha_mode

    if ha_mode:
        # Values must match source config
        assert result["ha_vip"] == config.get("ha_vip", "")
        assert result["ha_mgmt_ips"] == config.get("ha_mgmt_ips", [])
        assert result["ha_mysql_ips"] == config.get("ha_mysql_ips", [])
        assert result["ha_haproxy_ips"] == config.get("ha_haproxy_ips", [])
    else:
        # When ha_mode is False, all fields must be empty
        assert result["ha_vip"] == ""
        assert result["ha_mgmt_ips"] == []
        assert result["ha_mysql_ips"] == []
        assert result["ha_haproxy_ips"] == []

    # config_version must match
    expected_version = compute_config_version(config)
    assert result["config_version"] == expected_version


# ---------------------------------------------------------------------------
# Property 6: VM placement endpoint returns all registered entries
# ---------------------------------------------------------------------------


@given(entries=vm_placement_entries)
@settings(max_examples=100)
def test_property6_vm_placement_endpoint_returns_all_registered_entries(entries):
    """
    Feature: ha-config-sync, Property 6: VM placement endpoint returns all registered entries

    **Validates: Requirements 4.1, 4.2**

    For any set of VM placement entries recorded in the VMPlacementRegistry,
    the _build_vm_placement_response() returns a list containing exactly
    those entries, each with vm_name, role, and host_ip fields matching
    the recorded values.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        placement_file = os.path.join(tmpdir, "vm-placement.json")
        registry = VMPlacementRegistry(placement_file=placement_file)

        for vm_name, role, host_ip in entries:
            registry.record_placement(vm_name, role, host_ip)

        api = ClusterAPI.__new__(ClusterAPI)
        api.vm_placement_registry = registry

        result = api._build_vm_placement_response()

        assert "placements" in result
        placements = result["placements"]

        # Must have exactly the same number of entries
        assert len(placements) == len(entries)

        # Build expected set for comparison
        expected = {(vm_name, role, host_ip) for vm_name, role, host_ip in entries}
        actual = {(p["vm_name"], p["role"], p["host_ip"]) for p in placements}

        assert actual == expected

        # Each placement must have exactly these three keys
        for p in placements:
            assert set(p.keys()) == {"vm_name", "role", "host_ip"}


@settings(max_examples=1)
@given(data=st.data())
def test_property6_vm_placement_endpoint_empty_when_no_registry(data):
    """
    Feature: ha-config-sync, Property 6: VM placement endpoint returns all registered entries

    **Validates: Requirements 4.2**

    When no VMPlacementRegistry is configured, the endpoint returns an
    empty placements list.
    """
    api = ClusterAPI.__new__(ClusterAPI)
    api.vm_placement_registry = None

    result = api._build_vm_placement_response()
    assert result == {"placements": []}


# ---------------------------------------------------------------------------
# Property 7: Follower nodes endpoint returns all registered nodes
# ---------------------------------------------------------------------------


@given(node_ips=unique_ip_list)
@settings(max_examples=100)
def test_property7_follower_nodes_endpoint_returns_all_registered_nodes(node_ips):
    """
    Feature: ha-config-sync, Property 7: Follower nodes endpoint returns all registered nodes

    **Validates: Requirements 5.1, 5.2**

    For any set of node IPs added to the MembershipRegistry, the
    _build_follower_nodes_response() returns a list containing exactly
    those IPs.
    """
    mock_coordinator = MagicMock()
    mock_coordinator.get_vcontroller_nodes.return_value = list(node_ips)

    api = ClusterAPI.__new__(ClusterAPI)
    api.cluster_coordinator = mock_coordinator

    result = api._build_follower_nodes_response()

    assert "nodes" in result
    nodes = result["nodes"]

    # The response sorts the nodes
    assert nodes == sorted(node_ips)

    # All input IPs must be present
    assert set(nodes) == set(node_ips)


@settings(max_examples=1)
@given(data=st.data())
def test_property7_follower_nodes_endpoint_empty_when_no_coordinator(data):
    """
    Feature: ha-config-sync, Property 7: Follower nodes endpoint returns all registered nodes

    **Validates: Requirements 5.2**

    When no ClusterCoordinator is configured, the endpoint returns an
    empty nodes list.
    """
    api = ClusterAPI.__new__(ClusterAPI)
    api.cluster_coordinator = None

    result = api._build_follower_nodes_response()
    assert result == {"nodes": []}
