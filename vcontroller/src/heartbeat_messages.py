"""
Heartbeat message serialization for TCP-based health monitoring.

Defines HeartbeatMessage and HeartbeatAck dataclasses with JSON
serialization. Messages are newline-delimited JSON over TCP — each
message is a single JSON object followed by '\\n'.

Requirements: 8.1, 8.2, 8.3
"""

import json
import logging
import time
from dataclasses import dataclass, field, asdict
from typing import List, Optional, Union


@dataclass
class HeartbeatMessage:
    """Heartbeat sent by the coordinator to followers.

    Attributes:
        sender_ip: IP address of the sending node.
        timestamp: Unix timestamp when the message was created.
        membership: List of active node IPs known to the coordinator.
    """
    sender_ip: str
    timestamp: float
    membership: List[str] = field(default_factory=list)
    type: str = field(default="heartbeat", init=False)


@dataclass
class HeartbeatAck:
    """Acknowledgement sent by a follower back to the coordinator.

    Attributes:
        sender_ip: IP address of the acknowledging follower.
        timestamp: Unix timestamp when the ack was created.
    """
    sender_ip: str
    timestamp: float
    type: str = field(default="heartbeat_ack", init=False)


def serialize(msg: Union[HeartbeatMessage, HeartbeatAck]) -> bytes:
    """Serialize a heartbeat message to newline-delimited JSON bytes.

    Args:
        msg: A HeartbeatMessage or HeartbeatAck instance.

    Returns:
        UTF-8 encoded JSON followed by a newline character.
    """
    payload = asdict(msg)
    return (json.dumps(payload) + "\n").encode("utf-8")


def deserialize(data: bytes) -> Optional[Union[HeartbeatMessage, HeartbeatAck]]:
    """Deserialize bytes into a HeartbeatMessage or HeartbeatAck.

    Strips trailing whitespace/newlines before parsing. Returns None
    and logs a warning for malformed or unrecognised messages.

    Args:
        data: Raw bytes received from TCP.

    Returns:
        A HeartbeatMessage or HeartbeatAck, or None if the data is
        malformed or has an unknown type.
    """
    try:
        text = data.decode("utf-8").strip()
        if not text:
            logging.warning("heartbeat_messages: received empty message")
            return None

        obj = json.loads(text)

        if not isinstance(obj, dict):
            logging.warning("heartbeat_messages: expected JSON object, got %s", type(obj).__name__)
            return None

        msg_type = obj.get("type")

        if msg_type == "heartbeat":
            return HeartbeatMessage(
                sender_ip=str(obj["sender_ip"]),
                timestamp=float(obj["timestamp"]),
                membership=[str(ip) for ip in obj.get("membership", [])],
            )
        elif msg_type == "heartbeat_ack":
            return HeartbeatAck(
                sender_ip=str(obj["sender_ip"]),
                timestamp=float(obj["timestamp"]),
            )
        else:
            logging.warning("heartbeat_messages: unknown message type %r", msg_type)
            return None

    except (json.JSONDecodeError, UnicodeDecodeError, KeyError, TypeError, ValueError) as e:
        logging.warning("heartbeat_messages: malformed message discarded: %s", e)
        return None
