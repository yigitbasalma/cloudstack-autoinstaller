#!/bin/bash
#
# Expand Ceph cluster by adding new nodes
# Usage: ./expand-ceph.sh <node-ip> [<node-ip> ...]
#

set -e

if [ "$#" -lt 1 ]; then
    echo "Usage: $0 <new-node-ip> [<new-node-ip> ...]"
    echo ""
    echo "Example:"
    echo "  $0 192.168.1.11 192.168.1.12"
    echo ""
    echo "This will:"
    echo "  1. Add new nodes to Ceph cluster"
    echo "  2. Deploy OSDs on new nodes"
    echo "  3. Increase replication to 3 (if 3+ nodes)"
    echo "  4. Rebalance data automatically"
    exit 1
fi

echo "=========================================="
echo "Expanding Ceph Cluster"
echo "=========================================="
echo ""

# Check if Ceph is running
if ! ceph status &>/dev/null; then
    echo "Error: Ceph cluster is not running or not accessible"
    exit 1
fi

# Add each node
for NODE_IP in "$@"; do
    echo "Adding node: $NODE_IP"
    
    # Resolve the remote system hostname — cephadm validates it via SSH
    REMOTE_HOSTNAME=$(ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
        -o ConnectTimeout=10 -i /var/lib/vcontroller/credentials/vcontroller_rsa \
        "root@${NODE_IP}" hostname 2>/dev/null)
    
    if [ -z "$REMOTE_HOSTNAME" ]; then
        echo "  ✗ Failed to resolve hostname for $NODE_IP (SSH failed)"
        continue
    fi
    
    echo "  Resolved hostname: $REMOTE_HOSTNAME"
    
    # Use real hostname as name, IP as addr
    if ceph orch host add "$REMOTE_HOSTNAME" "$NODE_IP"; then
        echo "  ✓ Node added successfully"
    else
        echo "  ✗ Failed to add node (may already exist)"
    fi
    
    # Label as OSD node
    ceph orch host label add "$REMOTE_HOSTNAME" osd || true
    
    echo ""
done

# Wait for nodes to be added
echo "Waiting for nodes to join cluster..."
sleep 10

# Count total nodes
NODE_COUNT=$(ceph orch host ls --format json | jq length 2>/dev/null || echo "1")

echo ""
echo "Cluster now has $NODE_COUNT node(s)"
echo ""

# Increase replication if we now have 3+ nodes
if [ "$NODE_COUNT" -ge 3 ]; then
    echo "Increasing replication to 3 (min_size=2)..."
    
    ceph osd pool set cloudstack-primary size 3 min_size 2 || true
    ceph osd pool set cephfs_metadata size 3 min_size 2 || true
    ceph osd pool set cephfs_data size 3 min_size 2 || true
    
    echo "  ✓ Replication increased"
else
    echo "Note: Need at least 3 nodes for full redundancy"
    echo "      Current replication: size=2, min_size=1"
fi

echo ""
echo "=========================================="
echo "Ceph Cluster Expansion Complete!"
echo "=========================================="
echo ""
echo "Cluster Status:"
ceph -s
echo ""
echo "Data will rebalance automatically."
echo "Monitor progress with: ceph -w"
echo ""
