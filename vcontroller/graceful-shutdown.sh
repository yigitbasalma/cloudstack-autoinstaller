#!/bin/bash
#
# Graceful shutdown script for CloudStack hypervisor nodes.
#
# Migrates all CloudStack VMs on this host to a peer node in the cluster,
# then shuts down (or reboots) the machine.
#
# Usage:
#   sudo ./graceful-shutdown.sh              # shutdown after migration
#   sudo ./graceful-shutdown.sh --reboot     # reboot after migration
#   sudo ./graceful-shutdown.sh --shutdown   # explicit shutdown (default)
#

set -euo pipefail

# ── Configuration ────────────────────────────────────────────────────
CONFIG_FILE="/etc/cloudstack/config.yaml"
MEMBERS_FILE="/var/lib/vcontroller/members.json"
PLACEMENT_FILE="/var/lib/vcontroller/vm-placement.json"
SSH_KEY="/var/lib/vcontroller/credentials/vcontroller_rsa"
SSH_OPTS="-i $SSH_KEY -o StrictHostKeyChecking=no -o ConnectTimeout=10"
VM_SHUTDOWN_WAIT=15          # seconds to wait after virsh shutdown
# Use shared storage mount if available, otherwise local libvirt images
if mountpoint -q /mnt/system_reserved 2>/dev/null; then
    DISK_DIR="/mnt/system_reserved"
else
    DISK_DIR="/var/lib/libvirt/images"
fi
FAILOVER_LOCK="/var/lib/vcontroller/failover.lock"

# ── Parse arguments ──────────────────────────────────────────────────
ACTION="shutdown"
if [[ "${1:-}" == "--reboot" ]]; then
    ACTION="reboot"
elif [[ "${1:-}" == "--shutdown" ]]; then
    ACTION="shutdown"
fi

# Real binary paths — bypass any /usr/local/sbin guard wrappers
REAL_SHUTDOWN="/usr/sbin/shutdown"
REAL_REBOOT="/usr/sbin/reboot"

# ── Helpers ──────────────────────────────────────────────────────────
log()  { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"; }
fail() { log "ERROR: $*"; exit 1; }

require_root() {
    if [[ "$EUID" -ne 0 ]]; then
        fail "Please run as root (sudo)"
    fi
}

get_local_ip() {
    # Read host_ip from config (strip CIDR suffix)
    if [[ -f "$CONFIG_FILE" ]]; then
        local ip
        ip=$(python3 -c "
import yaml
with open('$CONFIG_FILE') as f:
    c = yaml.safe_load(f) or {}
print(c.get('host_ip','').split('/')[0])
" 2>/dev/null)
        if [[ -n "$ip" ]]; then
            echo "$ip"
            return
        fi
    fi
    # Fallback: detect from default route
    ip route get 8.8.8.8 | awk '{for(i=1;i<=NF;i++) if($i=="src") print $(i+1)}' | head -1
}

get_peer_nodes() {
    # Returns peer IPs (one per line), excluding local_ip.
    # Source 1: membership registry
    if [[ -f "$MEMBERS_FILE" ]]; then
        python3 -c "
import json, sys
local = sys.argv[1]
with open('$MEMBERS_FILE') as f:
    data = json.load(f)
nodes = data.get('nodes', data.get('active_nodes', []))
# Handle both list and dict formats
if isinstance(nodes, dict):
    nodes = list(nodes.keys())
for n in nodes:
    ip = n if isinstance(n, str) else n.get('ip','')
    if ip and ip != local:
        print(ip)
" "$LOCAL_IP" 2>/dev/null && return
    fi

    # Source 2: config file (coordinator_ip / mgmt_server)
    if [[ -f "$CONFIG_FILE" ]]; then
        python3 -c "
import yaml, sys
local = sys.argv[1]
with open('$CONFIG_FILE') as f:
    c = yaml.safe_load(f) or {}
for key in ('coordinator_ip', 'mgmt_server'):
    ip = c.get(key, '')
    if ip and ip != local:
        print(ip)
" "$LOCAL_IP" 2>/dev/null
    fi
}

get_local_cloudstack_vms() {
    # List running + inactive CloudStack VMs on this host
    virsh list --all --name 2>/dev/null | grep -i 'cloudstack' | grep -v '^$' || true
}

pick_target_node() {
    # Pick the first reachable peer node
    local peers
    peers=$(get_peer_nodes | sort -u)
    if [[ -z "$peers" ]]; then
        return 1
    fi
    while IFS= read -r peer; do
        if ssh $SSH_OPTS "root@$peer" "true" 2>/dev/null; then
            echo "$peer"
            return 0
        else
            log "  Peer $peer unreachable, trying next..."
        fi
    done <<< "$peers"
    return 1
}

migrate_vm() {
    local vm_name="$1"
    local target="$2"
    local disk_path="$DISK_DIR/${vm_name}.qcow2"
    local cloudinit_path="$DISK_DIR/${vm_name}-cloudinit.iso"

    log "  Migrating $vm_name → $target"

    # Step 1: Check if VM is running, shut it down
    local state
    state=$(virsh domstate "$vm_name" 2>/dev/null || echo "unknown")
    if [[ "$state" == "running" ]]; then
        log "    Shutting down $vm_name..."
        virsh shutdown "$vm_name" 2>/dev/null || true
        sleep "$VM_SHUTDOWN_WAIT"
        # Force destroy if still running
        state=$(virsh domstate "$vm_name" 2>/dev/null || echo "unknown")
        if [[ "$state" == "running" ]]; then
            log "    Force stopping $vm_name..."
            virsh destroy "$vm_name" 2>/dev/null || true
            sleep 2
        fi
    fi

    # Step 2: Dump VM XML
    local xml_file="/tmp/${vm_name}.xml"
    if ! virsh dumpxml "$vm_name" > "$xml_file" 2>/dev/null; then
        log "    ERROR: Failed to dump XML for $vm_name"
        return 1
    fi

    # Step 3: Copy disk image (skip if on shared storage)
    local shared_storage=false
    if mountpoint -q /mnt/system_reserved 2>/dev/null && [[ "$DISK_DIR" == "/mnt/system_reserved" ]]; then
        shared_storage=true
        log "    Disk on shared storage, skipping copy"
    else
        if [[ -f "$disk_path" ]]; then
            log "    Copying disk image..."
            if ! scp $SSH_OPTS "$disk_path" "root@${target}:${disk_path}" 2>/dev/null; then
                log "    ERROR: Failed to copy disk for $vm_name"
                rm -f "$xml_file"
                return 1
            fi
        else
            log "    WARNING: Disk $disk_path not found, skipping copy"
        fi
    fi

    # Step 4: Copy cloud-init ISO (best-effort, skip if shared storage)
    if ! $shared_storage; then
        if [[ -f "$cloudinit_path" ]]; then
            scp $SSH_OPTS "$cloudinit_path" "root@${target}:${cloudinit_path}" 2>/dev/null || true
        fi
    fi

    # Step 5: Define VM on target
    log "    Defining $vm_name on $target..."
    if ! scp $SSH_OPTS "$xml_file" "root@${target}:/tmp/${vm_name}.xml" 2>/dev/null; then
        log "    ERROR: Failed to copy XML to $target"
        rm -f "$xml_file"
        return 1
    fi
    if ! ssh $SSH_OPTS "root@${target}" "virsh define /tmp/${vm_name}.xml && rm -f /tmp/${vm_name}.xml" 2>/dev/null; then
        log "    ERROR: Failed to define $vm_name on $target"
        rm -f "$xml_file"
        return 1
    fi

    # Step 6: Start VM on target
    log "    Starting $vm_name on $target..."
    if ! ssh $SSH_OPTS "root@${target}" "virsh start $vm_name" 2>/dev/null; then
        log "    ERROR: Failed to start $vm_name on $target"
        rm -f "$xml_file"
        return 1
    fi

    # Step 7: Verify running on target
    local remote_state
    remote_state=$(ssh $SSH_OPTS "root@${target}" "virsh domstate $vm_name" 2>/dev/null || echo "unknown")
    if [[ "$remote_state" != "running" ]]; then
        log "    ERROR: $vm_name not running on $target after start (state: $remote_state)"
        rm -f "$xml_file"
        return 1
    fi

    # Step 8: Undefine locally
    log "    Removing $vm_name from local host..."
    virsh undefine "$vm_name" 2>/dev/null || true

    # Step 9: Send gratuitous ARP to update network switches
    log "    Sending gratuitous ARP for $vm_name..."
    sleep 5
    local vm_addrs
    vm_addrs=$(ssh $SSH_OPTS "root@${target}" \
        "virsh domifaddr $vm_name --source agent 2>/dev/null || virsh domifaddr $vm_name 2>/dev/null" \
        2>/dev/null || true)
    if [[ -n "$vm_addrs" ]]; then
        echo "$vm_addrs" | while read -r iface mac proto addr; do
            if [[ "$addr" == */* ]]; then
                local vm_ip="${addr%%/*}"
                local nic="${iface:-eth0}"
                [[ "$nic" == "-" ]] && nic="eth0"
                log "      ARP update: $vm_ip on $nic"
                ssh $SSH_OPTS "root@${target}" \
                    "virsh qemu-agent-command $vm_name '{\"execute\":\"guest-exec\",\"arguments\":{\"path\":\"arping\",\"arg\":[\"-c\",\"4\",\"-U\",\"-I\",\"$nic\",\"$vm_ip\"],\"capture-output\":true}}'" \
                    2>/dev/null || true
            fi
        done
    fi

    rm -f "$xml_file"
    log "    ✓ $vm_name migrated to $target"
    return 0
}

is_ceph_available() {
    command -v ceph &>/dev/null && ceph -s &>/dev/null 2>&1
}

ceph_pre_shutdown() {
    # Set noout + norebalance so the cluster doesn't start data
    # migration while this node is temporarily offline.
    if ! is_ceph_available; then
        return
    fi
    log "Ceph: setting noout and norebalance flags..."
    ceph osd set noout   2>/dev/null || log "  WARNING: failed to set noout"
    ceph osd set norebalance 2>/dev/null || log "  WARNING: failed to set norebalance"

    # Install a oneshot systemd service that unsets the flags on next boot.
    # This prevents the cluster from staying degraded if the operator
    # forgets to unset manually.
    cat > /etc/systemd/system/ceph-unset-flags.service <<'UNIT'
[Unit]
Description=Unset Ceph noout/norebalance flags after graceful shutdown
After=network-online.target ceph.target
Wants=network-online.target
ConditionPathExists=/usr/bin/ceph

[Service]
Type=oneshot
ExecStartPre=/bin/bash -c 'for i in $(seq 1 30); do ceph -s &>/dev/null && exit 0; sleep 5; done; exit 1'
ExecStart=/usr/bin/ceph osd unset noout
ExecStart=/usr/bin/ceph osd unset norebalance
ExecStartPost=/bin/systemctl disable ceph-unset-flags.service
RemainAfterExit=no

[Install]
WantedBy=multi-user.target
UNIT
    systemctl daemon-reload 2>/dev/null || true
    systemctl enable ceph-unset-flags.service 2>/dev/null || true
    log "Ceph: installed auto-unset service for next boot"

    log "Ceph: stopping Ceph daemons on this host..."

    # Stop all Ceph daemons managed by cephadm on this host.
    # cephadm uses systemd units named ceph-<fsid>@<daemon>.service
    local units
    units=$(systemctl list-units --type=service --state=running --no-legend 2>/dev/null \
            | awk '{print $1}' | grep '^ceph-' || true)
    if [[ -n "$units" ]]; then
        while IFS= read -r unit; do
            log "  Stopping $unit..."
            systemctl stop "$unit" 2>/dev/null || true
        done <<< "$units"
        log "Ceph: daemons stopped."
    else
        log "Ceph: no running ceph services found on this host."
    fi
}

ceph_post_boot_unset() {
    # Flags are now automatically unset by ceph-unset-flags.service on boot.
    if is_ceph_available; then
        log "Ceph: flags will be automatically unset on next boot via ceph-unset-flags.service"
    fi
}

update_placement_registry() {
    local vm_name="$1"
    local target="$2"
    if [[ -f "$PLACEMENT_FILE" ]]; then
        python3 -c "
import json, sys, time
vm, host = sys.argv[1], sys.argv[2]
with open('$PLACEMENT_FILE') as f:
    data = json.load(f)
placements = data.get('placements', {})
if vm not in placements:
    placements[vm] = {'role': vm.replace('cloudstack-','').rsplit('-',1)[0]}
placements[vm]['host_ip'] = host
data['placements'] = placements
data['updated_at'] = time.time()
with open('$PLACEMENT_FILE', 'w') as f:
    json.dump(data, f, indent=2)
" "$vm_name" "$target" 2>/dev/null || true
    fi
}

# ── Main ─────────────────────────────────────────────────────────────
require_root

# Create failover lock file to prevent VMHealthMonitor from interfering.
cleanup_lock() {
    rm -f "$FAILOVER_LOCK"
}
trap cleanup_lock EXIT
echo "$$" > "$FAILOVER_LOCK"

log "=========================================="
log "CloudStack Graceful Shutdown"
log "Action after migration: $ACTION"
log "=========================================="

LOCAL_IP=$(get_local_ip)
log "Local IP: $LOCAL_IP"

# Find CloudStack VMs on this host
VMS=$(get_local_cloudstack_vms)
if [[ -z "$VMS" ]]; then
    log "No CloudStack VMs on this host. Proceeding to $ACTION."
    if [[ "$ACTION" == "reboot" ]]; then exec "$REAL_REBOOT"; else exec "$REAL_SHUTDOWN" -h now; fi
fi

log ""
log "CloudStack VMs on this host:"
while IFS= read -r vm; do
    state=$(virsh domstate "$vm" 2>/dev/null || echo "unknown")
    log "  - $vm ($state)"
done <<< "$VMS"

# Find a target peer node
log ""
log "Looking for a peer node to migrate VMs to..."
TARGET=$(pick_target_node) || true
if [[ -z "$TARGET" ]]; then
    log ""
    log "WARNING: No reachable peer node found."
    log "VMs will be shut down locally without migration."
    log ""
    read -p "Continue with $ACTION anyway? (yes/no): " confirm
    if [[ "$confirm" != "yes" ]]; then
        log "Aborted."
        exit 0
    fi
    # Just shut down VMs locally
    while IFS= read -r vm; do
        state=$(virsh domstate "$vm" 2>/dev/null || echo "unknown")
        if [[ "$state" == "running" ]]; then
            log "  Shutting down $vm..."
            virsh shutdown "$vm" 2>/dev/null || true
        fi
    done <<< "$VMS"
    sleep "$VM_SHUTDOWN_WAIT"
    log "Proceeding to $ACTION..."
    ceph_pre_shutdown
    ceph_post_boot_unset
    if [[ "$ACTION" == "reboot" ]]; then exec "$REAL_REBOOT"; else exec "$REAL_SHUTDOWN" -h now; fi
fi

log "Target peer: $TARGET"
log ""

# Migrate each VM
MIGRATED=0
FAILED=0
while IFS= read -r vm; do
    if migrate_vm "$vm" "$TARGET"; then
        update_placement_registry "$vm" "$TARGET"
        MIGRATED=$((MIGRATED + 1))
    else
        FAILED=$((FAILED + 1))
    fi
done <<< "$VMS"

log ""
log "=========================================="
log "Migration complete: $MIGRATED succeeded, $FAILED failed"
log "=========================================="

if [[ "$FAILED" -gt 0 ]]; then
    log ""
    log "WARNING: $FAILED VM(s) failed to migrate."
    read -p "Continue with $ACTION anyway? (yes/no): " confirm
    if [[ "$confirm" != "yes" ]]; then
        log "Aborted. Fix migration issues and retry."
        exit 1
    fi
fi

log ""
log "Proceeding to $ACTION..."

# Handle Ceph: set noout/norebalance and stop daemons before powering off
ceph_pre_shutdown
ceph_post_boot_unset

if [[ "$ACTION" == "reboot" ]]; then exec "$REAL_REBOOT"; else exec "$REAL_SHUTDOWN" -h now; fi
