"""
HA configuration collector for post-installation HA enablement.

Collects management IPs, storage IPs (if separate), MySQL IPs,
HAProxy IPs, and a Virtual IP through a step-based guided flow.
"""

from typing import Dict, Optional

from src.ui_components import input_field, confirm_config, show_message
from src.validation import validate_ip


def should_show_enable_ha(config: dict) -> bool:
    """Return True when the 'Enable HA' menu option should be visible.

    The option is shown only in standalone create mode — i.e. when
    ``mode`` is ``'active'`` and ``ha_mode`` is falsy (False, None, or
    absent) and is_master is true.
    """
    return config.get('mode') == 'active' and not config.get('ha_mode') and config.get('is_master')


def _collect_ips(stdscr, label_prefix: str, count: int,
                 prefill_first: str = None) -> Optional[list]:
    """Collect a set of IP addresses with ESC back-navigation.

    Returns:
        list of IPs on success,
        "<<BACK>>" if user pressed ESC at the first IP,
        None on cancel (Ctrl+C).
    """
    ips = []
    i = 0
    while i < count:
        num = i + 1
        if i == 0 and prefill_first:
            label = (f"{label_prefix} {num} IP "
                     f"[Enter={prefill_first}]:")
            result = input_field(stdscr, label, validate_ip,
                                 "Invalid IP address",
                                 allow_back=True, allow_empty=True)
        else:
            label = f"{label_prefix} {num} IP:"
            result = input_field(stdscr, label, validate_ip,
                                 "Invalid IP address",
                                 allow_back=True)

        if result is None:
            return None
        if result == "<<BACK>>":
            if i == 0:
                return "<<BACK>>"
            i -= 1
            ips.pop()
            continue

        # Use prefill default when user presses Enter on first field
        if i == 0 and prefill_first and result == "":
            result = prefill_first

        ips.append(result)
        i += 1

    return ips


def collect_ha_config(stdscr, current_config: dict) -> Optional[dict]:
    """Collect HA configuration from operator.

    Uses a step-based flow with ESC back-navigation (same pattern as
    wizard.py).  Shows a confirmation summary before returning.

    Args:
        stdscr: curses window object.
        current_config: existing standalone configuration dict.

    Returns:
        dict with ha_mgmt_ips, ha_mysql_ips, ha_haproxy_ips, ha_vip,
        and optionally ha_storage_ips.  Returns None on cancel.
    """
    storage_separate = current_config.get('storage_separate', False)
    mgmt_ip = current_config.get('mgmt_ip', '')
    storage_ip = current_config.get('mgmt_storage_ip', '')
    mysql_ip = (current_config.get('mysql_ip')
                or current_config.get('db_host', ''))

    ha = {}
    step = 1

    while True:
        # Step 1: Collect 3 management IPs
        if step == 1:
            result = _collect_ips(stdscr, "Management Server", 3,
                                  prefill_first=mgmt_ip or None)
            if result is None:
                return None
            if result == "<<BACK>>":
                # ESC at first step → cancel
                return None
            ha['ha_mgmt_ips'] = result
            step = 2 if storage_separate else 3

        # Step 2: Collect 3 storage IPs (only if storage_separate)
        elif step == 2:
            result = _collect_ips(stdscr, "Storage Network", 3,
                                  prefill_first=storage_ip or None)
            if result is None:
                return None
            if result == "<<BACK>>":
                step = 1
                continue
            ha['ha_storage_ips'] = result
            step = 3

        # Step 3: Collect 3 MySQL IPs
        elif step == 3:
            result = _collect_ips(stdscr, "MySQL Server", 3,
                                  prefill_first=mysql_ip or None)
            if result is None:
                return None
            if result == "<<BACK>>":
                step = 2 if storage_separate else 1
                continue
            ha['ha_mysql_ips'] = result
            step = 4

        # Step 4: Collect 2 HAProxy IPs
        elif step == 4:
            result = _collect_ips(stdscr, "HAProxy Node", 2)
            if result is None:
                return None
            if result == "<<BACK>>":
                step = 3
                continue
            ha['ha_haproxy_ips'] = result
            step = 5

        # Step 5: Collect VIP
        elif step == 5:
            vip = input_field(stdscr,
                              "Virtual IP for HA Cluster (shared by HAProxy nodes):",
                              validate_ip, "Invalid IP address",
                              allow_back=True)
            if vip is None:
                return None
            if vip == "<<BACK>>":
                step = 4
                continue
            ha['ha_vip'] = vip
            step = 6

        # Step 6: Confirmation summary
        elif step == 6:
            summary = {
                "Management IPs": ha['ha_mgmt_ips'],
                "MySQL IPs": ha['ha_mysql_ips'],
                "HAProxy IPs": ha['ha_haproxy_ips'],
                "Virtual IP (VIP)": ha['ha_vip'],
            }
            if storage_separate and 'ha_storage_ips' in ha:
                summary["Storage IPs"] = ha['ha_storage_ips']

            if confirm_config(stdscr, summary):
                return ha
            else:
                # Rejected → restart from step 1
                ha = {}
                step = 1


def merge_ha_config(existing_config: dict, ha_config: dict) -> dict:
    """Merge HA configuration into existing standalone config.

    Preserves all existing keys and adds/updates HA-specific keys.
    Returns a new merged config dict (does not mutate inputs).

    Args:
        existing_config: current standalone configuration dict.
        ha_config: dict returned by collect_ha_config() with keys
            ha_mgmt_ips, ha_mysql_ips, ha_haproxy_ips, ha_vip,
            and optionally ha_storage_ips.

    Returns:
        New dict with all existing keys preserved, ha_mode set to True,
        all HA keys added, and db_host updated to the VIP.
    """
    merged = dict(existing_config)

    # Enable HA mode
    merged['ha_mode'] = True

    # Add HA keys from collected config
    merged['ha_mgmt_ips'] = list(ha_config['ha_mgmt_ips'])
    merged['ha_mysql_ips'] = list(ha_config['ha_mysql_ips'])
    merged['ha_haproxy_ips'] = list(ha_config['ha_haproxy_ips'])
    merged['ha_vip'] = ha_config['ha_vip']

    # Conditionally add storage IPs based on existing storage_separate flag
    if existing_config.get('storage_separate', False):
        merged['ha_storage_ips'] = list(ha_config['ha_storage_ips'])
    else:
        # Ensure ha_storage_ips is absent when storage is not separate
        merged.pop('ha_storage_ips', None)

    # Update db_host to VIP (HAProxy fronts MySQL)
    merged['db_host'] = ha_config['ha_vip']

    return merged
