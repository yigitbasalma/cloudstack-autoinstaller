#!/bin/bash
#
# Manual failover script for CloudStack.
#
# Migrates CloudStack VMs from this host (or a remote source) to another
# cluster node. Unlike graceful-shutdown.sh, this does NOT shut down
# or reboot the machine afterward.
#
# Usage:
#   sudo cloudstack-manual-failover                          # interactive: migrate all local VMs to auto-selected peer
#   sudo cloudstack-manual-failover --vm cloudstack-mysql-2     # migrate a single VM
#   sudo cloudstack-manual-failover --vm cloudstack-mysql-2 --vm cloudstack-management-1  # migrate multiple VMs
#   sudo cloudstack-manual-failover --target 192.168.1.31    # specify target host
#   sudo cloudstack-manual-failover --source 192.168.1.30    # migrate VMs FROM a remote host
#   sudo cloudstack-manual-failover --all                    # skip confirmation, migrate all
#   sudo cloudstack-manual-failover --list                   # just list VMs, don't migrate
#

set -euo pipefail

# ── Configuration ────────────────────────────────────────────────────
CONFIG_FILE="/etc/cloudstack/config.yaml"
MEMBERS_FILE="/var/lib/vcontroller/members.json"
PLACEMENT_FILE="/var/lib/vcontroller/vm-placement.json"
SSH_KEY="/var/lib/vcontroller/credentials/vcontroller_rsa"
SSH_OPTS="-i $SSH_KEY -o StrictHostKeyChecking=no -o ConnectTimeout=10"
VM_SHUTDOWN_WAIT=15
# Use shared storage mount if available, otherwise local libvirt images
if mountpoint -q /mnt/system_reserved 2>/dev/null; then
    DISK_DIR="/mnt/system_reserved"
else
    DISK_DIR="/var/lib/libvirt/images"
fi
FAILOVER_LOCK="/var/lib/vcontroller/failover.lock"

# ── Defaults ─────────────────────────────────────────────────────────
TARGET_IP=""
SOURCE_IP=""
VM_NAMES=()
MIGRATE_ALL=false
LIST_ONLY=false

# ── Parse arguments ──────────────────────────────────────────────────
while [[ $# -gt 0 ]]; do
    case "$1" in
        --target)  TARGET_IP="$2"; shift 2 ;;
        --source)  SOURCE_IP="$2"; shift 2 ;;
        --vm)      VM_NAMES+=("$2"); shift 2 ;;
        --all)     MIGRATE_ALL=true; shift ;;
        --list)    LIST_ONLY=true; shift ;;
        --help|-h)
            echo "Usage: $(basename "$0") [OPTIONS]"
            echo ""
            echo "Options:"
            echo "  --vm NAME       Migrate a specific VM (can be repeated)"
            echo "  --target IP     Specify target host IP"
            echo "  --source IP     Migrate VMs from a remote source host (default: local)"
            echo "  --all           Skip confirmation, migrate all VMs"
            echo "  --list          List VMs without migrating"
            echo "  --help          Show this help"
            exit 0
            ;;
        *)
            echo "Unknown option: $1 (use --help)"
            exit 1
            ;;
    esac
done

# ── Helpers ──────────────────────────────────────────────────────────
log()  { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"; }
fail() { log "ERROR: $*"; exit 1; }

get_local_ip() {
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
    ip route get 8.8.8.8 | awk '{for(i=1;i<=NF;i++) if($i=="src") print $(i+1)}' | head -1
}

get_peer_nodes() {
    local exclude="$1"
    if [[ -f "$MEMBERS_FILE" ]]; then
        python3 -c "
import json, sys
exclude = sys.argv[1]
with open('$MEMBERS_FILE') as f:
    data = json.load(f)
nodes = data.get('nodes', data.get('active_nodes', []))
if isinstance(nodes, dict):
    nodes = list(nodes.keys())
for n in nodes:
    ip = n if isinstance(n, str) else n.get('ip','')
    if ip and ip != exclude:
        print(ip)
" "$exclude" 2>/dev/null && return
    fi

    if [[ -f "$CONFIG_FILE" ]]; then
        python3 -c "
import yaml, sys
exclude = sys.argv[1]
with open('$CONFIG_FILE') as f:
    c = yaml.safe_load(f) or {}
for key in ('coordinator_ip', 'mgmt_server'):
    ip = c.get(key, '')
    if ip and ip != exclude:
        print(ip)
" "$exclude" 2>/dev/null
    fi
}

get_cloudstack_vms() {
    # $1 = host IP (empty or "local" means local)
    local host="$1"
    if [[ -z "$host" || "$host" == "$LOCAL_IP" ]]; then
        virsh list --all --name 2>/dev/null | grep -i 'cloudstack' | grep -v '^$' || true
    else
        ssh $SSH_OPTS "root@${host}" "virsh list --all --name" 2>/dev/null | grep -i 'cloudstack' | grep -v '^$' || true
    fi
}

get_vm_state() {
    local host="$1"
    local vm="$2"
    if [[ -z "$host" || "$host" == "$LOCAL_IP" ]]; then
        virsh domstate "$vm" 2>/dev/null || echo "unknown"
    else
        ssh $SSH_OPTS "root@${host}" "virsh domstate $vm" 2>/dev/null || echo "unknown"
    fi
}

pick_target_node() {
    local exclude="$1"
    local peers
    peers=$(get_peer_nodes "$exclude" | sort -u)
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
    local source="$2"
    local target="$3"
    local is_local_source=false
    local disk_path="$DISK_DIR/${vm_name}.qcow2"
    local cloudinit_path="$DISK_DIR/${vm_name}-cloudinit.iso"

    [[ -z "$source" || "$source" == "$LOCAL_IP" ]] && is_local_source=true

    log "  Migrating $vm_name: $source → $target"

    # Step 1: Shut down VM on source
    local state
    state=$(get_vm_state "$source" "$vm_name")
    if [[ "$state" == "running" ]]; then
        log "    Shutting down $vm_name on $source..."
        if $is_local_source; then
            virsh shutdown "$vm_name" 2>/dev/null || true
        else
            ssh $SSH_OPTS "root@${source}" "virsh shutdown $vm_name" 2>/dev/null || true
        fi
        sleep "$VM_SHUTDOWN_WAIT"
        # Force if still running
        state=$(get_vm_state "$source" "$vm_name")
        if [[ "$state" == "running" ]]; then
            log "    Force stopping $vm_name..."
            if $is_local_source; then
                virsh destroy "$vm_name" 2>/dev/null || true
            else
                ssh $SSH_OPTS "root@${source}" "virsh destroy $vm_name" 2>/dev/null || true
            fi
            sleep 2
        fi
    fi

    # Step 2: Dump VM XML
    local xml_file="/tmp/${vm_name}.xml"
    if $is_local_source; then
        if ! virsh dumpxml "$vm_name" > "$xml_file" 2>/dev/null; then
            log "    ERROR: Failed to dump XML for $vm_name"
            return 1
        fi
    else
        if ! ssh $SSH_OPTS "root@${source}" "virsh dumpxml $vm_name" > "$xml_file" 2>/dev/null; then
            log "    ERROR: Failed to dump XML for $vm_name from $source"
            return 1
        fi
    fi

    # Step 3: Copy disk image (skip if on shared storage)
    local shared_storage=false
    if mountpoint -q /mnt/system_reserved 2>/dev/null && [[ "$DISK_DIR" == "/mnt/system_reserved" ]]; then
        shared_storage=true
        log "    Disk on shared storage, skipping copy"
    else
        log "    Copying disk image..."
        if $is_local_source; then
            if [[ -f "$disk_path" ]]; then
                if ! scp $SSH_OPTS "$disk_path" "root@${target}:${disk_path}"; then
                    log "    ERROR: Failed to copy disk for $vm_name"
                    rm -f "$xml_file"
                    return 1
                fi
            else
                log "    WARNING: Disk $disk_path not found locally, skipping copy"
            fi
        else
            # Remote source → remote target: copy via source
            if ! ssh $SSH_OPTS "root@${source}" \
                "scp $SSH_OPTS '${disk_path}' 'root@${target}:${disk_path}'" 2>/dev/null; then
                log "    WARNING: Disk copy from $source to $target failed, continuing"
            fi
        fi
    fi

    # Step 4: Copy cloud-init ISO (best-effort, skip if shared storage)
    if ! $shared_storage; then
        if $is_local_source; then
            [[ -f "$cloudinit_path" ]] && scp $SSH_OPTS "$cloudinit_path" "root@${target}:${cloudinit_path}" 2>/dev/null || true
        else
            ssh $SSH_OPTS "root@${source}" \
                "scp $SSH_OPTS '${cloudinit_path}' 'root@${target}:${cloudinit_path}'" 2>/dev/null || true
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

    # Step 7: Verify running
    local remote_state
    remote_state=$(ssh $SSH_OPTS "root@${target}" "virsh domstate $vm_name" 2>/dev/null || echo "unknown")
    if [[ "$remote_state" != "running" ]]; then
        log "    ERROR: $vm_name not running on $target (state: $remote_state)"
        rm -f "$xml_file"
        return 1
    fi

    # Step 8: Undefine on source
    log "    Removing $vm_name from $source..."
    if $is_local_source; then
        virsh undefine "$vm_name" 2>/dev/null || true
    else
        ssh $SSH_OPTS "root@${source}" "virsh undefine $vm_name" 2>/dev/null || true
    fi

    # Step 9: Send gratuitous ARP to update network switches
    # After migration the VM's MAC is behind a different physical port.
    # Without this, SSH is very slow until ARP caches expire (1-5 min).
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
if [[ "$EUID" -ne 0 ]]; then
    fail "Please run as root (sudo)"
fi

# Create failover lock file to prevent VMHealthMonitor from interfering.
# Removed automatically on exit (normal, error, or signal).
cleanup_lock() {
    rm -f "$FAILOVER_LOCK"
}
trap cleanup_lock EXIT
echo "$$" > "$FAILOVER_LOCK"

LOCAL_IP=$(get_local_ip)

# Determine source host
if [[ -n "$SOURCE_IP" ]]; then
    SRC="$SOURCE_IP"
    log "Source host: $SRC (remote)"
    # Verify source is reachable
    if ! ssh $SSH_OPTS "root@${SRC}" "true" 2>/dev/null; then
        fail "Source host $SRC is unreachable"
    fi
else
    SRC="$LOCAL_IP"
    log "Source host: $SRC (local)"
fi

log "=========================================="
log "CloudStack Manual Failover"
log "=========================================="

# Get VMs on source
ALL_VMS=$(get_cloudstack_vms "$SRC")
if [[ -z "$ALL_VMS" ]]; then
    log "No CloudStack VMs found on $SRC. Nothing to do."
    exit 0
fi

# Filter to specified VMs if any
if [[ ${#VM_NAMES[@]} -gt 0 ]]; then
    for vm in "${VM_NAMES[@]}"; do
        if ! echo "$ALL_VMS" | grep -qx "$vm"; then
            fail "VM '$vm' not found on $SRC. Available VMs:"$'\n'"$ALL_VMS"
        fi
    done
    VMS=$(printf '%s\n' "${VM_NAMES[@]}")
else
    VMS="$ALL_VMS"
fi

# List mode
if $LIST_ONLY; then
    log ""
    log "CloudStack VMs on $SRC:"
    while IFS= read -r vm; do
        state=$(get_vm_state "$SRC" "$vm")
        log "  - $vm ($state)"
    done <<< "$VMS"
    exit 0
fi

# Show what will be migrated
log ""
log "VMs to migrate from $SRC:"
while IFS= read -r vm; do
    state=$(get_vm_state "$SRC" "$vm")
    log "  - $vm ($state)"
done <<< "$VMS"

# Determine target host
if [[ -n "$TARGET_IP" ]]; then
    # Verify target is reachable
    if ! ssh $SSH_OPTS "root@${TARGET_IP}" "true" 2>/dev/null; then
        fail "Target host $TARGET_IP is unreachable"
    fi
    TARGET="$TARGET_IP"
else
    log ""
    log "Auto-selecting target host..."
    TARGET=$(pick_target_node "$SRC") || true
    if [[ -z "$TARGET" ]]; then
        fail "No reachable peer node found. Use --target IP to specify one."
    fi
fi

log "Target host: $TARGET"
log ""

# Confirm unless --all
if ! $MIGRATE_ALL; then
    VM_COUNT=$(echo "$VMS" | wc -l | tr -d ' ')
    read -p "Migrate $VM_COUNT VM(s) from $SRC to $TARGET? (yes/no): " confirm
    if [[ "$confirm" != "yes" ]]; then
        log "Aborted."
        exit 0
    fi
    echo ""
fi

# Migrate
MIGRATED=0
FAILED=0
while IFS= read -r vm; do
    if migrate_vm "$vm" "$SRC" "$TARGET"; then
        update_placement_registry "$vm" "$TARGET"
        MIGRATED=$((MIGRATED + 1))
    else
        FAILED=$((FAILED + 1))
    fi
done <<< "$VMS"

log ""
log "=========================================="
log "Failover complete: $MIGRATED succeeded, $FAILED failed"
log "=========================================="

[[ "$FAILED" -gt 0 ]] && exit 1
exit 0
