"""
HA configuration synchronization utilities.

Provides deterministic config versioning, HA config transform helpers,
and the follower-side HAConfigPoller for coordinator/follower
synchronization.

Requirements: 7.1, 7.2, 7.3, 7.4, 8.1, 8.2, 8.3, 8.4, 9.1, 9.2, 9.3
"""

import hashlib
import json
import logging
import threading
import urllib.request
import urllib.error
from typing import Optional

from src.config import load_config, save_config

logger = logging.getLogger(__name__)


# The HA config fields used for version computation, in canonical order.
_HA_FIELDS = ("ha_mode", "ha_vip", "ha_mgmt_ips", "ha_mysql_ips", "ha_haproxy_ips")


def compute_config_version(ha_config: dict) -> str:
    """Compute a deterministic SHA-256 hash of HA config fields.

    Extracts the five HA fields, serialises them to a canonical JSON
    string (sorted keys, no extra whitespace), and returns the hex
    digest.  Identical inputs always produce the same output; any
    field change produces a different hash.

    Args:
        ha_config: Dict with keys ha_mode, ha_vip, ha_mgmt_ips,
                   ha_mysql_ips, ha_haproxy_ips.

    Returns:
        Hex digest string of the SHA-256 hash.

    Requirements: 9.1, 9.2, 9.3
    """
    subset = {field: ha_config.get(field) for field in _HA_FIELDS}
    canonical = json.dumps(subset, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def apply_ha_activation(local_config: dict, ha_config: dict) -> dict:
    """Apply HA activation settings to a follower's local config.

    Copies the HA fields from the coordinator's config into the local
    config and sets ``mgmt_server`` to the VIP so the hypervisor agent
    connects through the HA virtual IP.

    Args:
        local_config: The follower's current config dict (modified in place).
        ha_config: The HA config received from the coordinator, containing
                   ha_mode, ha_vip, ha_mgmt_ips, ha_mysql_ips, ha_haproxy_ips.

    Returns:
        The modified *local_config* dict.

    Requirements: 8.1
    """
    local_config["ha_mode"] = ha_config["ha_mode"]
    local_config["ha_vip"] = ha_config["ha_vip"]
    local_config["ha_mgmt_ips"] = ha_config["ha_mgmt_ips"]
    local_config["ha_mysql_ips"] = ha_config["ha_mysql_ips"]
    local_config["ha_haproxy_ips"] = ha_config["ha_haproxy_ips"]
    local_config["mgmt_server"] = ha_config["ha_vip"]
    return local_config


def apply_ha_deactivation(local_config: dict, coordinator_ip: str) -> dict:
    """Apply HA deactivation settings to a follower's local config.

    Sets ``ha_mode`` to False, removes the HA-specific fields
    (``ha_vip``, ``ha_mgmt_ips``, ``ha_mysql_ips``, ``ha_haproxy_ips``),
    and restores ``mgmt_server`` to the coordinator's direct IP so the
    hypervisor agent connects to the original management server.

    Args:
        local_config: The follower's current config dict (modified in place).
        coordinator_ip: The coordinator's management IP to restore as
                        ``mgmt_server``.

    Returns:
        The modified *local_config* dict.

    Requirements: 8.3
    """
    local_config["ha_mode"] = False
    for key in ("ha_vip", "ha_mgmt_ips", "ha_mysql_ips", "ha_haproxy_ips"):
        local_config.pop(key, None)
    local_config["mgmt_server"] = coordinator_ip
    return local_config


class HAConfigPoller:
    """Polls the coordinator for HA config changes and applies them locally.

    Runs a daemon thread that periodically checks the coordinator's
    ``/api/v1/ha-status`` endpoint.  When the ``config_version`` changes,
    the full HA config is fetched from ``/api/v1/ha-config`` and applied
    to the local node (activation or deactivation).

    Requirements: 7.1, 7.2, 7.3, 7.4, 8.1, 8.2, 8.3, 8.4
    """

    def __init__(
        self,
        coordinator_ip: str,
        coordinator_port: int = 8199,
        poll_interval: float = 30.0,
        on_config_changed=None,
    ):
        self.coordinator_ip = coordinator_ip
        self.coordinator_port = coordinator_port
        self.poll_interval = poll_interval
        self.on_config_changed = on_config_changed

        self._last_config_version = None
        self._running = False
        self._thread = None

        # Load persisted config version from state so we don't re-apply
        # on every vcontroller restart.
        self._load_persisted_version()

    # -- public API ----------------------------------------------------------

    def start(self) -> None:
        """Start the polling thread (daemon)."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._running = True
        self._thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._thread.start()
        logger.info(
            "HAConfigPoller started (coordinator=%s:%s, interval=%.1fs)",
            self.coordinator_ip,
            self.coordinator_port,
            self.poll_interval,
        )

    def update_coordinator_ip(self, new_ip: str) -> None:
        """Atomically update the coordinator IP used for polling.

        If new_ip matches the current coordinator_ip, this is a no-op.
        The change takes effect on the next poll cycle without restart.

        Requirements: 3.1, 3.2, 3.3
        """
        if new_ip == self.coordinator_ip:
            logger.debug(
                "Coordinator IP unchanged (%s), no update needed", new_ip
            )
            return
        old_ip = self.coordinator_ip
        self.coordinator_ip = new_ip
        logger.info("Coordinator IP updated: %s -> %s", old_ip, new_ip)

    def stop(self) -> None:
        """Stop the polling thread and wait for it to finish."""
        self._running = False
        if self._thread is not None:
            self._thread.join()
            self._thread = None
        logger.info("HAConfigPoller stopped")

    # -- internal ------------------------------------------------------------

    def _load_persisted_version(self) -> None:
        """Load the last known config version from the state file."""
        try:
            from src.config import load_state
            state = load_state()
            version = state.get("ha_config_version")
            if version:
                self._last_config_version = version
                logger.info("Loaded persisted HA config version: %s", version)
        except Exception:
            logger.debug("Could not load persisted HA config version")

    def _persist_version(self, version: str) -> None:
        """Save the config version to the state file."""
        try:
            from src.config import load_state, save_state
            state = load_state()
            state["ha_config_version"] = version
            save_state(state)
        except Exception:
            logger.warning("Could not persist HA config version")

    def _poll_loop(self) -> None:
        """Main polling loop: sleep, check ha-status, fetch config if changed."""
        while self._running:
            # Sleep first, then poll (design spec: sleep poll_interval first).
            self._interruptible_sleep(self.poll_interval)
            if not self._running:
                break

            status = self._fetch_ha_status()
            if status is None:
                continue

            remote_version = status.get("config_version")
            if remote_version is None:
                continue

            if remote_version != self._last_config_version:
                logger.info(
                    "Config version changed: %s -> %s",
                    self._last_config_version,
                    remote_version,
                )
                ha_config = self._fetch_ha_config()
                if ha_config is not None:
                    try:
                        self._apply_ha_config(ha_config)
                        self._last_config_version = remote_version
                        self._persist_version(remote_version)
                    except Exception:
                        logger.exception("Failed to apply HA config")

    def _interruptible_sleep(self, seconds: float) -> None:
        """Sleep in small increments so stop() is responsive."""
        elapsed = 0.0
        step = min(1.0, seconds)
        while elapsed < seconds and self._running:
            remaining = seconds - elapsed
            threading.Event().wait(timeout=min(step, remaining))
            elapsed += step

    def _fetch_ha_status(self) -> Optional[dict]:
        """GET /api/v1/ha-status from the coordinator.

        Returns parsed JSON dict or None on any error.
        """
        url = (
            f"http://{self.coordinator_ip}:{self.coordinator_port}"
            f"/api/v1/ha-status"
        )
        return self._http_get_json(url)

    def _fetch_ha_config(self) -> Optional[dict]:
        """GET /api/v1/ha-config from the coordinator.

        Returns parsed JSON dict or None on any error.
        """
        url = (
            f"http://{self.coordinator_ip}:{self.coordinator_port}"
            f"/api/v1/ha-config"
        )
        return self._http_get_json(url)

    def _http_get_json(self, url: str) -> Optional[dict]:
        """Perform an HTTP GET and return parsed JSON, or None on error."""
        try:
            req = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(req, timeout=10) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            logger.warning("HTTP request to %s failed: HTTP %d", url, exc.code)
        except urllib.error.URLError as exc:
            logger.warning("HTTP request to %s failed: %s", url, exc)
        except (json.JSONDecodeError, ValueError) as exc:
            logger.warning("Invalid JSON from %s: %s", url, exc)
        except Exception as exc:
            logger.warning("Unexpected error fetching %s: %s", url, exc)
        return None

    def _apply_ha_config(self, ha_config: dict) -> None:
        """Update local config and trigger agent redeployment.

        If ``ha_mode`` is True in the received config, applies HA
        activation; otherwise applies HA deactivation (restoring
        ``mgmt_server`` to the coordinator IP).

        After updating the config file, invokes the ``on_config_changed``
        callback (typically ``deploy_local_hypervisor_agent``).
        """
        local_config = load_config() or {}

        if ha_config.get("ha_mode"):
            apply_ha_activation(local_config, ha_config)
            logger.info("Applied HA activation (vip=%s)", ha_config.get("ha_vip"))
        else:
            apply_ha_deactivation(local_config, self.coordinator_ip)
            logger.info("Applied HA deactivation (coordinator=%s)", self.coordinator_ip)

        save_config(local_config)

        if self.on_config_changed is not None:
            try:
                self.on_config_changed(local_config)
            except Exception:
                logger.exception("on_config_changed callback failed")
