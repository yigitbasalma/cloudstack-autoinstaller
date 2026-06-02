# Feature: coordinator-udp-discovery, Property 1: Announcement payload serialization round-trip and structure
# Feature: coordinator-udp-discovery, Property 4: Malformed data is rejected
"""
Property-based tests for coordinator UDP discovery:
  - Announcement payload serialization round-trip and structure
  - Malformed data is rejected

Validates: Requirements 1.2, 1.3, 2.4
"""

import json
import os
import sys

from hypothesis import given, settings, assume
from hypothesis import strategies as st

# Add vcontroller to path so we can import the module under test
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))

from src.coordinator_announcer import (
    AnnouncementPayload,
    serialize_announcement,
    deserialize_announcement,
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

# Non-empty cluster names (printable ASCII, no control chars)
cluster_name_strategy = st.text(
    alphabet=st.characters(whitelist_categories=("L", "N", "P"), max_codepoint=127),
    min_size=1,
    max_size=50,
)

# Unix timestamps (positive floats)
timestamp_strategy = st.floats(
    min_value=0.0, max_value=2_000_000_000.0, allow_nan=False, allow_infinity=False
)


# ---------------------------------------------------------------------------
# Property 1: Announcement payload serialization round-trip and structure
# ---------------------------------------------------------------------------


@given(
    coordinator_ip=ipv4_address,
    cluster_name=cluster_name_strategy,
    timestamp=timestamp_strategy,
)
@settings(max_examples=100)
def test_property1_announcement_payload_round_trip_and_structure(
    coordinator_ip, cluster_name, timestamp
):
    """
    Feature: coordinator-udp-discovery, Property 1: Announcement payload serialization round-trip and structure

    **Validates: Requirements 1.2, 1.3**

    For any valid AnnouncementPayload (with arbitrary coordinator_ip,
    cluster_name, and timestamp), serializing to JSON bytes and then
    deserializing back SHALL produce an equivalent payload. Additionally,
    the intermediate JSON string SHALL contain the keys coordinator_ip,
    cluster_name, timestamp, and type.
    """
    payload = AnnouncementPayload(
        coordinator_ip=coordinator_ip,
        cluster_name=cluster_name,
        timestamp=timestamp,
    )

    # Serialize
    data = serialize_announcement(payload)

    # Verify intermediate JSON structure contains required keys
    json_obj = json.loads(data.decode("utf-8"))
    assert "coordinator_ip" in json_obj
    assert "cluster_name" in json_obj
    assert "timestamp" in json_obj
    assert "type" in json_obj
    assert json_obj["type"] == "coordinator_announcement"

    # Deserialize round-trip
    result = deserialize_announcement(data)
    assert result is not None, "Deserialization of valid payload must not return None"

    # Equivalence check
    assert result.coordinator_ip == payload.coordinator_ip
    assert result.cluster_name == payload.cluster_name
    assert result.timestamp == payload.timestamp
    assert result.type == payload.type


# ---------------------------------------------------------------------------
# Property 4: Malformed data is rejected
# ---------------------------------------------------------------------------


@given(data=st.binary(min_size=1, max_size=500))
@settings(max_examples=100)
def test_property4_malformed_random_bytes_rejected(data):
    """
    Feature: coordinator-udp-discovery, Property 4: Malformed data is rejected

    **Validates: Requirements 2.4**

    For any byte string that is not valid JSON, deserialization SHALL
    return None.
    """
    # Skip if the random bytes happen to be valid coordinator announcement JSON
    try:
        obj = json.loads(data.decode("utf-8"))
        if (
            isinstance(obj, dict)
            and obj.get("type") == "coordinator_announcement"
            and "coordinator_ip" in obj
            and "cluster_name" in obj
            and "timestamp" in obj
        ):
            assume(False)  # Extremely unlikely, but skip if it happens
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
        pass  # Expected — this is the case we want to test

    result = deserialize_announcement(data)
    assert result is None, "Malformed data must be rejected (return None)"


# Required fields for a valid announcement
_REQUIRED_FIELDS = {"coordinator_ip", "cluster_name", "timestamp", "type"}

# Strategy: valid JSON dict but missing at least one required field
_json_value = st.one_of(
    st.text(min_size=0, max_size=20),
    st.integers(min_value=-1000, max_value=1000),
    st.floats(allow_nan=False, allow_infinity=False),
    st.booleans(),
    st.none(),
)


@given(
    fields_to_include=st.sets(
        st.sampled_from(sorted(_REQUIRED_FIELDS)), min_size=0, max_size=3
    ),
    extra_values=st.dictionaries(
        keys=st.text(
            alphabet=st.characters(whitelist_categories=("L",), max_codepoint=127),
            min_size=1,
            max_size=10,
        ),
        values=_json_value,
        min_size=0,
        max_size=3,
    ),
)
@settings(max_examples=100)
def test_property4_json_missing_required_fields_rejected(fields_to_include, extra_values):
    """
    Feature: coordinator-udp-discovery, Property 4: Malformed data is rejected

    **Validates: Requirements 2.4**

    For any valid JSON dict that is missing at least one required field
    (coordinator_ip, cluster_name, timestamp, type), deserialization
    SHALL return None.
    """
    # Ensure we're actually missing at least one required field
    assume(fields_to_include != _REQUIRED_FIELDS)

    obj = {}
    if "coordinator_ip" in fields_to_include:
        obj["coordinator_ip"] = "10.0.0.1"
    if "cluster_name" in fields_to_include:
        obj["cluster_name"] = "test-cluster"
    if "timestamp" in fields_to_include:
        obj["timestamp"] = 1234567890.0
    if "type" in fields_to_include:
        obj["type"] = "coordinator_announcement"

    # Add extra fields that are not required
    for k, v in extra_values.items():
        if k not in _REQUIRED_FIELDS:
            obj[k] = v

    data = json.dumps(obj).encode("utf-8")
    result = deserialize_announcement(data)
    assert result is None, (
        f"JSON missing required fields {_REQUIRED_FIELDS - fields_to_include} "
        f"must be rejected"
    )


# ---------------------------------------------------------------------------
# Import CoordinatorDiscovery for Property 2, 3, 5
# ---------------------------------------------------------------------------

from src.coordinator_discovery import CoordinatorDiscovery


# ---------------------------------------------------------------------------
# Property 2: Valid payload updates coordinator state
# ---------------------------------------------------------------------------


@given(
    coordinator_ip=ipv4_address,
    cluster_name=cluster_name_strategy,
    timestamp=timestamp_strategy,
)
@settings(max_examples=100)
def test_property2_valid_payload_updates_coordinator_state(
    coordinator_ip, cluster_name, timestamp
):
    """
    Feature: coordinator-udp-discovery, Property 2: Valid payload updates coordinator state

    **Validates: Requirements 2.2**

    For any valid AnnouncementPayload with a cluster_name matching the
    local cluster, processing the payload SHALL update the recorded
    coordinator_ip to match the payload's coordinator_ip.
    """
    discovery = CoordinatorDiscovery(cluster_name=cluster_name)

    payload = AnnouncementPayload(
        coordinator_ip=coordinator_ip,
        cluster_name=cluster_name,
        timestamp=timestamp,
    )
    data = serialize_announcement(payload)

    discovery._process_payload(data)

    assert discovery.get_current_coordinator() == coordinator_ip, (
        f"Expected coordinator_ip={coordinator_ip!r}, "
        f"got {discovery.get_current_coordinator()!r}"
    )


# ---------------------------------------------------------------------------
# Property 3: Mismatched cluster name is discarded
# ---------------------------------------------------------------------------


@given(
    coordinator_ip=ipv4_address,
    local_cluster=cluster_name_strategy,
    remote_cluster=cluster_name_strategy,
    timestamp=timestamp_strategy,
)
@settings(max_examples=100)
def test_property3_mismatched_cluster_name_discarded(
    coordinator_ip, local_cluster, remote_cluster, timestamp
):
    """
    Feature: coordinator-udp-discovery, Property 3: Mismatched cluster name is discarded

    **Validates: Requirements 2.3**

    For any valid AnnouncementPayload where the cluster_name does not
    match the local cluster name, processing the payload SHALL leave
    the recorded coordinator_ip unchanged.
    """
    assume(local_cluster != remote_cluster)

    discovery = CoordinatorDiscovery(cluster_name=local_cluster)

    # Record the state before processing
    coordinator_before = discovery.get_current_coordinator()

    payload = AnnouncementPayload(
        coordinator_ip=coordinator_ip,
        cluster_name=remote_cluster,
        timestamp=timestamp,
    )
    data = serialize_announcement(payload)

    discovery._process_payload(data)

    assert discovery.get_current_coordinator() == coordinator_before, (
        f"Coordinator should remain {coordinator_before!r} after mismatched "
        f"cluster payload, but got {discovery.get_current_coordinator()!r}"
    )


# ---------------------------------------------------------------------------
# Property 5: Coordinator change detection triggers callback
# ---------------------------------------------------------------------------


@given(
    ip1=ipv4_address,
    ip2=ipv4_address,
    cluster_name=cluster_name_strategy,
    ts1=timestamp_strategy,
    ts2=timestamp_strategy,
)
@settings(max_examples=100)
def test_property5_coordinator_change_triggers_callback(
    ip1, ip2, cluster_name, ts1, ts2
):
    """
    Feature: coordinator-udp-discovery, Property 5: Coordinator change detection triggers callback

    **Validates: Requirements 2.5**

    For any sequence of two valid AnnouncementPayloads with the same
    cluster_name but different coordinator_ip values, processing them
    in order SHALL invoke the on_coordinator_changed callback exactly
    once with the second payload's coordinator_ip.
    """
    assume(ip1 != ip2)

    callback_calls = []

    discovery = CoordinatorDiscovery(
        cluster_name=cluster_name,
        on_coordinator_changed=lambda ip: callback_calls.append(ip),
    )

    # Process first payload — sets initial coordinator
    payload1 = AnnouncementPayload(
        coordinator_ip=ip1,
        cluster_name=cluster_name,
        timestamp=ts1,
    )
    discovery._process_payload(serialize_announcement(payload1))

    # Clear callback calls from the initial set (first payload triggers
    # a change from None -> ip1)
    callback_calls.clear()

    # Process second payload — should trigger exactly one callback
    payload2 = AnnouncementPayload(
        coordinator_ip=ip2,
        cluster_name=cluster_name,
        timestamp=ts2,
    )
    discovery._process_payload(serialize_announcement(payload2))

    assert len(callback_calls) == 1, (
        f"Expected exactly 1 callback invocation, got {len(callback_calls)}"
    )
    assert callback_calls[0] == ip2, (
        f"Callback should receive ip2={ip2!r}, got {callback_calls[0]!r}"
    )


# ---------------------------------------------------------------------------
# Import HAConfigPoller for Property 6
# ---------------------------------------------------------------------------

from src.ha_config_sync import HAConfigPoller


# ---------------------------------------------------------------------------
# Property 6: update_coordinator_ip updates the polling target
# ---------------------------------------------------------------------------


@given(
    initial_ip=ipv4_address,
    new_ip=ipv4_address,
)
@settings(max_examples=100)
def test_property6_update_coordinator_ip_updates_polling_target(initial_ip, new_ip):
    """
    Feature: coordinator-udp-discovery, Property 6: update_coordinator_ip updates the polling target

    **Validates: Requirements 3.1, 3.2**

    For any valid IPv4 address string, calling update_coordinator_ip(new_ip)
    on an HAConfigPoller SHALL result in coordinator_ip being equal to new_ip.
    """
    poller = HAConfigPoller(coordinator_ip=initial_ip)

    poller.update_coordinator_ip(new_ip)

    assert poller.coordinator_ip == new_ip, (
        f"Expected coordinator_ip={new_ip!r} after update, "
        f"got {poller.coordinator_ip!r}"
    )
