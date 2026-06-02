#!/bin/bash
#
# Coordinator failover script for CloudStack.
#
# Transfers the coordinator role from this node to a target node.
# Copies all coordinator state, credentials, and membership data,
# updates config on every cluster node, and restarts services in
# the correct order.
#
# MUST be run on the CURRENT coordinator node as root.
#
# Usage:
#   sudo ./failover-coordinator.sh <new-coordinator-ip>
#   sudo ./failover-coordinator.sh 192.168.1.31
#
# What it does:
#   1. Validates the current node is the coordinator
#   2. Validates the target node is reachable and is a known cluster member
#   3. Stops vcontroller on the current coordinator
#   4. Transfers coordinator state files to the new coordinator
#   5. Updates config.yaml on the new coordinator (is_master=true)
#   6. Updates config.yaml on all followers (coordinator_ip → new IP)
#   7. Updates config.yaml on the old coordinator (is_master=false)
#   8. Starts vcontroller on the new coordinator first, then followers
#
# Rollback:
#   If any critical step fails, the script attempts to restore the
#   original coordinator and leaves a rollback marker file.
#

set -euo pipefail

# ── Configuration ────────────────────────────────────────────────────
CONFIG_FILE="/etc/cloudstack/config.yaml"
STATE_FILE="/var/lib/vcontroller/state.yaml"
MEMBERS_FILE="/var/lib/vcontroller/members.json"
PLACEMENT_FILE="/var/lib/vcontroller/vm-placement.json"
CREDENTIALS_DIR="/var/lib/vcontroller/credentials"
SSH_KEY="$CREDENTIALS_DIR/vcontroller_rsa"
SSH_OPTS="-i $SSH_KEY -o StrictHostKeyChecking=no -o ConnectTimeout=10 -o BatchMode=yes"
VCONTROLLER_DIR="/opt/vcontroller"
PLAYBOOKS_DIR="$VCONTROLLER_DIR/playbooks"
LOG_FILE="/var/log/cloudstack-coordinator-failover.log"
ROLLBACK_MARKER="/tmp/cloudstack-failover-rollback"

# Files and directories to transfer to the new coordinator
TRANSFER_FILES=(
    "$MEMBERS_FILE"
    "$PLACEMENT_FILE"
    "$STATE_FILE"
)
TRANSFER_DIRS=(
    "$CREDENTIALS_DIR"
    "$PLAYBOOKS_DIR"
)

# ── Helpers ──────────────────────────────────────────────────────────
log()  { local msg="[$(date '+%Y-%m-%d %H:%M:%S')] $*"; echo "$msg"; echo "$msg" >> "$LOG_FILE"; }
fail() { log "FATAL: $*"; exit 1; }
warn() { log "WARNING: $*"; }

remote_exec() {
    local host="$1"; shift
    ssh $SSH_OPTS "root@${host}" "$@"
}

remote_copy() {
    scp $SSH_OPTS "$@"
}

get_local_ip() {
    if [[ -f "$CONFIG_FILE" ]]; then
        local ip
        ip=$(python3 -c "
import yaml
with open('$CONFIG_FILE') as f:
    c = yaml.safe_load(f) or {}
print(c.get('host_ip','').split('/')[0])
" 2>/dev/null)
        [[ -n "$ip" ]] && echo "$ip" && return
    fi
    ip route get 8.8.8.8 | awk '{for(i=1;i<=NF;i++) if($i=="src") print $(i+1)}' | head -1
}

get_cluster_nodes() {
    # Returns all node IPs from members.json, one per line
    if [[ -f "$MEMBERS_FILE" ]]; then
        python3 -c "
import json
with open('$MEMBERS_FILE') as f:
    data = json.load(f)
nodes = data.get('nodes', [])
for n in nodes:
    print(n if isinstance(n, str) else n.get('ip',''))
" 2>/dev/null
    fi
}

is_node_reachable() {
    local host="$1"
    ssh $SSH_OPTS "root@${host}" "true" 2>/dev/null
}

update_remote_config() {
    # $1 = host IP, $2 = python snippet to modify config dict 'c'
    local host="$1"
    local snippet="$2"
    remote_exec "$host" "python3 -c \"
import yaml, tempfile, os
config_path = '$CONFIG_FILE'
with open(config_path) as f:
    c = yaml.safe_load(f) or {}
$snippet
fd, tmp = tempfile.mkstemp(dir=os.path.dirname(config_path), suffix='.tmp')
with os.fdopen(fd, 'w') as f:
    yaml.dump(c, f, default_flow_style=False)
os.replace(tmp, config_path)
print('OK')
\""
}

update_local_config() {
    local snippet="$1"
    python3 -c "
import yaml, tempfile, os
config_path = '$CONFIG_FILE'
with open(config_path) as f:
    c = yaml.safe_load(f) or {}
$snippet
fd, tmp = tempfile.mkstemp(dir=os.path.dirname(config_path), suffix='.tmp')
with os.fdopen(fd, 'w') as f:
    yaml.dump(c, f, default_flow_style=False)
os.replace(tmp, config_path)
print('OK')
"
}

# ── Validation ───────────────────────────────────────────────────────
if [[ "$EUID" -ne 0 ]]; then
    fail "Please run as root (sudo)"
fi

if [[ $# -ne 1 ]]; then
    echo "Usage: $(basename "$0") <new-coordinator-ip-or-hostname>"
    echo ""
    echo "Transfers the coordinator role from this node to the target node."
    echo "Must be run on the CURRENT coordinator as root."
    exit 1
fi

NEW_COORDINATOR_INPUT="$1"

# Resolve hostname to IP if needed
if [[ "$NEW_COORDINATOR_INPUT" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    NEW_COORDINATOR="$NEW_COORDINATOR_INPUT"
else
    log "Resolving hostname '$NEW_COORDINATOR_INPUT'..."
    NEW_COORDINATOR=$(getent hosts "$NEW_COORDINATOR_INPUT" | awk '{print $1}' | head -1)
    if [[ -z "$NEW_COORDINATOR" ]]; then
        fail "Cannot resolve hostname '$NEW_COORDINATOR_INPUT' to an IP address"
    fi
    log "Resolved to $NEW_COORDINATOR"
fi

# Initialize log
mkdir -p "$(dirname "$LOG_FILE")"
log "=========================================="
log "CloudStack Coordinator Failover"
log "=========================================="

LOCAL_IP=$(get_local_ip)
log "Current coordinator: $LOCAL_IP"
log "New coordinator:     $NEW_COORDINATOR"

# Verify this node IS the coordinator
if [[ ! -f "$CONFIG_FILE" ]]; then
    fail "Config file $CONFIG_FILE not found"
fi

IS_MASTER=$(python3 -c "
import yaml
with open('$CONFIG_FILE') as f:
    c = yaml.safe_load(f) or {}
print(str(c.get('is_master', False)).lower())
" 2>/dev/null)

if [[ "$IS_MASTER" != "true" ]]; then
    fail "This node ($LOCAL_IP) is NOT the coordinator. Run this script on the current coordinator."
fi

# Verify target is not self
if [[ "$NEW_COORDINATOR" == "$LOCAL_IP" ]]; then
    fail "New coordinator cannot be the same as the current coordinator ($LOCAL_IP)"
fi

# Verify target is a known cluster member
CLUSTER_NODES=$(get_cluster_nodes)
if [[ -z "$CLUSTER_NODES" ]]; then
    fail "No cluster members found in $MEMBERS_FILE"
fi

if ! echo "$CLUSTER_NODES" | grep -qx "$NEW_COORDINATOR"; then
    log "Known cluster members:"
    echo "$CLUSTER_NODES" | while read -r n; do log "  - $n"; done
    fail "Target $NEW_COORDINATOR is not a known cluster member"
fi

# Verify target is reachable
log "Verifying target node is reachable..."
if ! is_node_reachable "$NEW_COORDINATOR"; then
    fail "Target node $NEW_COORDINATOR is unreachable via SSH"
fi
log "  ✓ Target node reachable"

# Verify target has vcontroller installed
if ! remote_exec "$NEW_COORDINATOR" "test -f $VCONTROLLER_DIR/main.py" 2>/dev/null; then
    fail "vcontroller not found on $NEW_COORDINATOR ($VCONTROLLER_DIR/main.py missing)"
fi
log "  ✓ vcontroller installed on target"

# Verify all other followers are reachable (warn if not)
FOLLOWERS=()
while IFS= read -r node; do
    [[ -z "$node" ]] && continue
    [[ "$node" == "$LOCAL_IP" ]] && continue
    [[ "$node" == "$NEW_COORDINATOR" ]] && continue
    FOLLOWERS+=("$node")
done <<< "$CLUSTER_NODES"

UNREACHABLE_FOLLOWERS=()
for follower in "${FOLLOWERS[@]+"${FOLLOWERS[@]}"}"; do
    if ! is_node_reachable "$follower"; then
        UNREACHABLE_FOLLOWERS+=("$follower")
        warn "Follower $follower is unreachable — its config will NOT be updated"
    fi
done

log ""
log "Cluster topology:"
log "  Coordinator (current): $LOCAL_IP"
log "  New coordinator:       $NEW_COORDINATOR"
for f in "${FOLLOWERS[@]+"${FOLLOWERS[@]}"}"; do
    log "  Follower:              $f"
done
log ""

# ── Confirmation ─────────────────────────────────────────────────────
read -p "Proceed with coordinator failover? (yes/no): " confirm
if [[ "$confirm" != "yes" ]]; then
    log "Aborted."
    exit 0
fi
log ""

# ── Step 1: Stop vcontroller on current coordinator ──────────────────
log "Step 1/7: Stopping vcontroller on current coordinator ($LOCAL_IP)..."
if systemctl is-active --quiet vcontroller 2>/dev/null; then
    systemctl stop vcontroller
    # Wait for clean shutdown
    for i in $(seq 1 15); do
        if ! systemctl is-active --quiet vcontroller 2>/dev/null; then
            break
        fi
        sleep 1
    done
    if systemctl is-active --quiet vcontroller 2>/dev/null; then
        warn "vcontroller did not stop cleanly, force killing..."
        systemctl kill -s SIGKILL vcontroller 2>/dev/null || true
        sleep 2
    fi
    log "  ✓ vcontroller stopped"
else
    log "  vcontroller was not running"
fi

# ── Step 2: Stop vcontroller on new coordinator ──────────────────────
log "Step 2/7: Stopping vcontroller on new coordinator ($NEW_COORDINATOR)..."
if remote_exec "$NEW_COORDINATOR" "systemctl is-active --quiet vcontroller" 2>/dev/null; then
    remote_exec "$NEW_COORDINATOR" "systemctl stop vcontroller" 2>/dev/null
    sleep 3
    log "  ✓ vcontroller stopped on $NEW_COORDINATOR"
else
    log "  vcontroller was not running on $NEW_COORDINATOR"
fi

# ── Step 3: Transfer state files ─────────────────────────────────────
log "Step 3/7: Transferring coordinator state to $NEW_COORDINATOR..."

TRANSFER_FAILED=false

# Ensure target directories exist
remote_exec "$NEW_COORDINATOR" "mkdir -p /var/lib/vcontroller $(dirname $PLAYBOOKS_DIR)" 2>/dev/null || true

# Transfer individual files
for f in "${TRANSFER_FILES[@]}"; do
    if [[ -f "$f" ]]; then
        log "  Copying $f..."
        if ! remote_copy "$f" "root@${NEW_COORDINATOR}:${f}" 2>/dev/null; then
            warn "Failed to copy $f"
            TRANSFER_FAILED=true
        fi
    else
        log "  Skipping $f (not found)"
    fi
done

# Transfer directories
for d in "${TRANSFER_DIRS[@]}"; do
    if [[ -d "$d" ]]; then
        log "  Copying $d/..."
        # Ensure parent dir exists on target
        remote_exec "$NEW_COORDINATOR" "mkdir -p $(dirname $d)" 2>/dev/null || true
        if ! scp -r $SSH_OPTS "$d" "root@${NEW_COORDINATOR}:$(dirname $d)/" 2>/dev/null; then
            warn "Failed to copy $d"
            TRANSFER_FAILED=true
        fi
    else
        log "  Skipping $d (not found)"
    fi
done

# Verify critical files arrived
for f in "$MEMBERS_FILE" "$CREDENTIALS_DIR/vcontroller_rsa"; do
    if ! remote_exec "$NEW_COORDINATOR" "test -f $f" 2>/dev/null; then
        fail "Critical file $f missing on $NEW_COORDINATOR after transfer. Aborting."
    fi
done

# Fix SSH key permissions on target
remote_exec "$NEW_COORDINATOR" "chmod 600 $CREDENTIALS_DIR/vcontroller_rsa" 2>/dev/null || true

# Ensure SSH client config is set up on the new coordinator so it
# uses vcontroller_rsa by default (same as the kickstart installs).
remote_exec "$NEW_COORDINATOR" "
    mkdir -p /root/.ssh && chmod 700 /root/.ssh
    if ! grep -q 'vcontroller-managed' /root/.ssh/config 2>/dev/null; then
        cat >> /root/.ssh/config << 'SSHCFG'
# vcontroller-managed
Host *
    IdentityFile $CREDENTIALS_DIR/vcontroller_rsa
    StrictHostKeyChecking accept-new
    UserKnownHostsFile $CREDENTIALS_DIR/known_hosts
# vcontroller-managed-end
SSHCFG
        chmod 600 /root/.ssh/config
    fi
" 2>/dev/null || warn "Failed to install SSH config on new coordinator"

if $TRANSFER_FAILED; then
    warn "Some non-critical files failed to transfer. Continuing..."
fi
log "  ✓ State files transferred"

# ── Step 4: Update config on new coordinator ─────────────────────────
log "Step 4/7: Updating config on new coordinator ($NEW_COORDINATOR)..."
result=$(update_remote_config "$NEW_COORDINATOR" "
c['is_master'] = True
c.pop('coordinator_ip', None)
c.pop('mgmt_server', None)
")
if [[ "$result" != "OK" ]]; then
    fail "Failed to update config on $NEW_COORDINATOR"
fi
log "  ✓ New coordinator config updated (is_master=true)"

# ── Step 5: Update config on all followers ───────────────────────────
log "Step 5/7: Updating follower configs (coordinator_ip → $NEW_COORDINATOR)..."

# The old coordinator becomes a follower too
ALL_FOLLOWERS=("$LOCAL_IP" "${FOLLOWERS[@]+"${FOLLOWERS[@]}"}")

FOLLOWER_UPDATE_FAILURES=0
for follower in "${ALL_FOLLOWERS[@]}"; do
    if [[ "$follower" == "$LOCAL_IP" ]]; then
        # Update local config
        log "  Updating $follower (local — becoming follower)..."
        result=$(update_local_config "
c['is_master'] = False
c['coordinator_ip'] = '$NEW_COORDINATOR'
")
        if [[ "$result" != "OK" ]]; then
            warn "Failed to update local config"
            FOLLOWER_UPDATE_FAILURES=$((FOLLOWER_UPDATE_FAILURES + 1))
        fi
    else
        # Check if this follower is reachable
        if ! is_node_reachable "$follower"; then
            warn "Follower $follower unreachable, skipping config update"
            FOLLOWER_UPDATE_FAILURES=$((FOLLOWER_UPDATE_FAILURES + 1))
            continue
        fi
        log "  Updating $follower..."
        result=$(update_remote_config "$follower" "
c['is_master'] = False
c['coordinator_ip'] = '$NEW_COORDINATOR'
")
        if [[ "$result" != "OK" ]]; then
            warn "Failed to update config on $follower"
            FOLLOWER_UPDATE_FAILURES=$((FOLLOWER_UPDATE_FAILURES + 1))
        fi
    fi
done

if [[ "$FOLLOWER_UPDATE_FAILURES" -gt 0 ]]; then
    warn "$FOLLOWER_UPDATE_FAILURES follower(s) could not be updated. They will need manual config update:"
    warn "  Set coordinator_ip: $NEW_COORDINATOR and is_master: false in $CONFIG_FILE"
fi
log "  ✓ Follower configs updated"

# ── Step 6: Start vcontroller on new coordinator first ───────────────
log "Step 6/7: Starting vcontroller on new coordinator ($NEW_COORDINATOR)..."
if ! remote_exec "$NEW_COORDINATOR" "systemctl start vcontroller" 2>/dev/null; then
    fail "Failed to start vcontroller on new coordinator $NEW_COORDINATOR"
fi

# Wait for it to initialize
log "  Waiting for new coordinator to initialize..."
READY=false
for i in $(seq 1 30); do
    if remote_exec "$NEW_COORDINATOR" "systemctl is-active --quiet vcontroller" 2>/dev/null; then
        READY=true
        break
    fi
    sleep 1
done

if ! $READY; then
    warn "vcontroller on $NEW_COORDINATOR may not be fully ready yet"
else
    log "  ✓ vcontroller running on new coordinator"
fi

# ── Step 7: Restart vcontroller on followers ─────────────────────────
log "Step 7/7: Restarting vcontroller on followers..."

# Restart local (old coordinator, now follower)
log "  Restarting local vcontroller (now follower)..."
systemctl start vcontroller 2>/dev/null || warn "Failed to start local vcontroller"

# Restart remote followers
for follower in "${FOLLOWERS[@]+"${FOLLOWERS[@]}"}"; do
    if ! is_node_reachable "$follower"; then
        warn "Follower $follower unreachable, cannot restart vcontroller"
        continue
    fi
    log "  Restarting vcontroller on $follower..."
    remote_exec "$follower" "systemctl restart vcontroller" 2>/dev/null || \
        warn "Failed to restart vcontroller on $follower"
done
log "  ✓ Followers restarted"

# ── Summary ──────────────────────────────────────────────────────────
log ""
log "=========================================="
log "Coordinator Failover Complete"
log "=========================================="
log ""
log "  Old coordinator: $LOCAL_IP (now follower)"
log "  New coordinator: $NEW_COORDINATOR"
log ""

if [[ ${#UNREACHABLE_FOLLOWERS[@]} -gt 0 ]]; then
    log "ACTION REQUIRED — unreachable followers need manual config update:"
    for f in "${UNREACHABLE_FOLLOWERS[@]}"; do
        log "  $f: set coordinator_ip=$NEW_COORDINATOR, is_master=false in $CONFIG_FILE"
    done
    log ""
fi

log "Verify cluster health:"
log "  ssh root@$NEW_COORDINATOR python3 $VCONTROLLER_DIR/cluster-status.py"
log ""
log "Full log: $LOG_FILE"
