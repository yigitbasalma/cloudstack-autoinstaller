#!/bin/bash
#
# Show CloudStack VM distribution across cluster nodes.
#
# Queries each cluster node via SSH and lists which VMs are running where.
#
# Usage:
#   sudo cloudstack-vm-distribution
#

set -euo pipefail

CONFIG_FILE="/etc/cloudstack/config.yaml"
MEMBERS_FILE="/var/lib/vcontroller/members.json"
PLACEMENT_FILE="/var/lib/vcontroller/vm-placement.json"
SSH_KEY="/var/lib/vcontroller/credentials/vcontroller_rsa"
SSH_OPTS="-i $SSH_KEY -o StrictHostKeyChecking=no -o ConnectTimeout=5 -o BatchMode=yes"

# ── Helpers ──────────────────────────────────────────────────────────

get_local_ip() {
    if [[ -f "$CONFIG_FILE" ]]; then
        python3 -c "
import yaml
with open('$CONFIG_FILE') as f:
    c = yaml.safe_load(f) or {}
print(c.get('host_ip','').split('/')[0])
" 2>/dev/null || true
    fi
}

get_cluster_nodes() {
    # Read all node IPs from members.json
    if [[ -f "$MEMBERS_FILE" ]]; then
        python3 -c "
import json
with open('$MEMBERS_FILE') as f:
    data = json.load(f)
for n in data.get('nodes', []):
    ip = n if isinstance(n, str) else n.get('ip','')
    if ip:
        print(ip)
" 2>/dev/null || true
    fi
}

is_coordinator() {
    local ip="$1"
    local local_ip="$2"
    # Only the local node's config tells us if it's the coordinator
    if [[ "$ip" == "$local_ip" ]] && [[ -f "$CONFIG_FILE" ]]; then
        python3 -c "
import yaml
with open('$CONFIG_FILE') as f:
    c = yaml.safe_load(f) or {}
print('yes' if c.get('is_master') else 'no')
" 2>/dev/null || echo "no"
    else
        echo "no"
    fi
}

# ── Main ─────────────────────────────────────────────────────────────

LOCAL_IP=$(get_local_ip)

# Read nodes into an array
mapfile -t NODE_ARRAY < <(get_cluster_nodes)

if [[ ${#NODE_ARRAY[@]} -eq 0 ]]; then
    echo "ERROR: No cluster nodes found in $MEMBERS_FILE" >&2
    NODE_ARRAY=("$LOCAL_IP")
fi

NODE_COUNT=${#NODE_ARRAY[@]}

echo ""
echo "═══════════════════════════════════════════════════════════"
echo "  CloudStack VM Distribution  ($NODE_COUNT node(s))"
echo "═══════════════════════════════════════════════════════════"
echo ""

TOTAL_VMS=0
TOTAL_RUNNING=0

for node in "${NODE_ARRAY[@]}"; do
    [[ -z "$node" ]] && continue

    # Get hostname and check reachability
    reachable=true
    if [[ "$node" == "$LOCAL_IP" ]]; then
        node_hostname=$(hostname -s 2>/dev/null || echo "unknown")
    else
        node_hostname=$(ssh $SSH_OPTS "root@${node}" "hostname -s" 2>/dev/null)
        if [[ -z "$node_hostname" ]]; then
            node_hostname="unreachable"
            reachable=false
        fi
    fi

    # Determine role
    role="follower"
    if [[ "$(is_coordinator "$node" "$LOCAL_IP")" == "yes" ]]; then
        role="coordinator"
    fi

    # Handle unreachable nodes early
    if ! $reachable; then
        echo "┌─ $node [UNREACHABLE]"
        echo "│  ✗ Cannot connect via SSH"
        echo "└──"
        echo ""
        continue
    fi

    # Get VM list with state in one SSH call
    # virsh list --all gives: Id  Name  State
    if [[ "$node" == "$LOCAL_IP" ]]; then
        vm_list=$(virsh list --all 2>/dev/null | awk 'NR>2 && NF>0 {
            name=$2; state=$3; for(i=4;i<=NF;i++) state=state" "$i;
            if(name != "") print name"|"state
        }' || true)
    else
        vm_list=$(ssh $SSH_OPTS "root@${node}" "virsh list --all" 2>/dev/null | awk 'NR>2 && NF>0 {
            name=$2; state=$3; for(i=4;i<=NF;i++) state=state" "$i;
            if(name != "") print name"|"state
        }' || true)
    fi

    echo "┌─ $node ($node_hostname) [$role]"

    if [[ -z "$vm_list" ]]; then
        echo "│  (no VMs)"
    else
        node_vm_count=0
        node_running=0

        while IFS='|' read -r vm_name vm_state; do
            [[ -z "$vm_name" ]] && continue
            node_vm_count=$((node_vm_count + 1))

            # Trim whitespace
            vm_state=$(echo "$vm_state" | xargs)

            case "$vm_state" in
                running)    marker="●" ; node_running=$((node_running + 1)) ;;
                "shut off") marker="○" ;;
                paused)     marker="◑" ;;
                *)          marker="?" ;;
            esac

            echo "│  $marker $vm_name ($vm_state)"
        done <<< "$vm_list"

        TOTAL_VMS=$((TOTAL_VMS + node_vm_count))
        TOTAL_RUNNING=$((TOTAL_RUNNING + node_running))
        echo "│  ── $node_running/$node_vm_count running"
    fi

    echo "└──"
    echo ""
done

echo "═══════════════════════════════════════════════════════════"
echo "  Total: $TOTAL_RUNNING running / $TOTAL_VMS VMs"
echo "═══════════════════════════════════════════════════════════"
echo ""
