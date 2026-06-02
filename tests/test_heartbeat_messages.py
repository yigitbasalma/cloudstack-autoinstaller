"""
Unit tests for heartbeat message serialization.

Validates: Requirements 8.1, 8.2, 8.3
"""

import importlib.util
import json
import os
import sys

import pytest

# Add vcontroller to sys.path so internal imports resolve
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))

_mod_path = os.path.join(
    os.path.dirname(__file__), "..", "vcontroller", "src", "heartbeat_messages.py"
)
_spec = importlib.util.spec_from_file_location("vc_heartbeat_messages", _mod_path)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
HeartbeatMessage = _mod.HeartbeatMessage
HeartbeatAck = _mod.HeartbeatAck
serialize = _mod.serialize
deserialize = _mod.deserialize


class TestHeartbeatMessageDataclass:
    """HeartbeatMessage dataclass construction."""

    def test_type_field_is_heartbeat(self):
        msg = HeartbeatMessage(sender_ip="10.0.0.1", timestamp=1700000000.0)
        assert msg.type == "heartbeat"

    def test_default_membership_is_empty(self):
        msg = HeartbeatMessage(sender_ip="10.0.0.1", timestamp=1700000000.0)
        assert msg.membership == []

    def test_membership_stored(self):
        msg = HeartbeatMessage(
            sender_ip="10.0.0.1",
            timestamp=1700000000.0,
            membership=["10.0.0.1", "10.0.0.2"],
        )
        assert msg.membership == ["10.0.0.1", "10.0.0.2"]


class TestHeartbeatAckDataclass:
    """HeartbeatAck dataclass construction."""

    def test_type_field_is_heartbeat_ack(self):
        ack = HeartbeatAck(sender_ip="10.0.0.2", timestamp=1700000000.1)
        assert ack.type == "heartbeat_ack"

    def test_fields_stored(self):
        ack = HeartbeatAck(sender_ip="10.0.0.2", timestamp=1700000000.1)
        assert ack.sender_ip == "10.0.0.2"
        assert ack.timestamp == 1700000000.1


class TestSerialize:
    """serialize() produces newline-delimited JSON bytes. (Req 8.1)"""

    def test_heartbeat_message_is_bytes(self):
        msg = HeartbeatMessage(sender_ip="10.0.0.1", timestamp=1700000000.0)
        result = serialize(msg)
        assert isinstance(result, bytes)

    def test_heartbeat_message_ends_with_newline(self):
        msg = HeartbeatMessage(sender_ip="10.0.0.1", timestamp=1700000000.0)
        result = serialize(msg)
        assert result.endswith(b"\n")

    def test_heartbeat_message_valid_json(self):
        msg = HeartbeatMessage(
            sender_ip="10.0.0.1",
            timestamp=1700000000.0,
            membership=["10.0.0.1", "10.0.0.2"],
        )
        result = serialize(msg)
        obj = json.loads(result.decode("utf-8"))
        assert obj["type"] == "heartbeat"
        assert obj["sender_ip"] == "10.0.0.1"
        assert obj["timestamp"] == 1700000000.0
        assert obj["membership"] == ["10.0.0.1", "10.0.0.2"]

    def test_heartbeat_ack_valid_json(self):
        ack = HeartbeatAck(sender_ip="10.0.0.2", timestamp=1700000000.1)
        result = serialize(ack)
        obj = json.loads(result.decode("utf-8"))
        assert obj["type"] == "heartbeat_ack"
        assert obj["sender_ip"] == "10.0.0.2"
        assert obj["timestamp"] == 1700000000.1


class TestDeserializeRoundTrip:
    """Serialize then deserialize produces equivalent object. (Req 8.2)"""

    def test_heartbeat_message_round_trip(self):
        original = HeartbeatMessage(
            sender_ip="192.168.1.10",
            timestamp=1700000000.0,
            membership=["192.168.1.10", "192.168.1.11"],
        )
        data = serialize(original)
        restored = deserialize(data)
        assert isinstance(restored, HeartbeatMessage)
        assert restored.sender_ip == original.sender_ip
        assert restored.timestamp == original.timestamp
        assert restored.membership == original.membership
        assert restored.type == "heartbeat"

    def test_heartbeat_ack_round_trip(self):
        original = HeartbeatAck(
            sender_ip="192.168.1.11",
            timestamp=1700000000.1,
        )
        data = serialize(original)
        restored = deserialize(data)
        assert isinstance(restored, HeartbeatAck)
        assert restored.sender_ip == original.sender_ip
        assert restored.timestamp == original.timestamp
        assert restored.type == "heartbeat_ack"

    def test_heartbeat_empty_membership_round_trip(self):
        original = HeartbeatMessage(
            sender_ip="10.0.0.1",
            timestamp=1000.0,
            membership=[],
        )
        data = serialize(original)
        restored = deserialize(data)
        assert isinstance(restored, HeartbeatMessage)
        assert restored.membership == []


class TestDeserializeMalformed:
    """Malformed messages return None without crashing. (Req 8.3)"""

    def test_empty_bytes(self):
        assert deserialize(b"") is None

    def test_whitespace_only(self):
        assert deserialize(b"   \n  ") is None

    def test_invalid_json(self):
        assert deserialize(b"not json at all\n") is None

    def test_json_array_instead_of_object(self):
        assert deserialize(b'[1, 2, 3]\n') is None

    def test_json_number(self):
        assert deserialize(b'42\n') is None

    def test_missing_type_field(self):
        data = json.dumps({"sender_ip": "10.0.0.1", "timestamp": 1.0}).encode()
        assert deserialize(data) is None

    def test_unknown_type(self):
        data = json.dumps({"type": "unknown", "sender_ip": "10.0.0.1", "timestamp": 1.0}).encode()
        assert deserialize(data) is None

    def test_missing_sender_ip(self):
        data = json.dumps({"type": "heartbeat", "timestamp": 1.0}).encode()
        assert deserialize(data) is None

    def test_missing_timestamp(self):
        data = json.dumps({"type": "heartbeat", "sender_ip": "10.0.0.1"}).encode()
        assert deserialize(data) is None

    def test_random_bytes(self):
        assert deserialize(b'\x80\x81\x82\xff\xfe') is None

    def test_truncated_json(self):
        assert deserialize(b'{"type": "heart') is None

    def test_null_type(self):
        data = json.dumps({"type": None, "sender_ip": "10.0.0.1", "timestamp": 1.0}).encode()
        assert deserialize(data) is None
