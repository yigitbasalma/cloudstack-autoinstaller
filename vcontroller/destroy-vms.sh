#!/bin/bash
#
# Destroy CloudStack VMs and clean up for recreation
#

set -e

echo "=========================================="
echo "CloudStack VM Cleanup Script"
echo "=========================================="
echo ""

# Check if running as root
if [ "$EUID" -ne 0 ]; then 
    echo "ERROR: Please run as root (sudo)"
    exit 1
fi

# All known CloudStack VM names
ALL_VMS=(
    "cloudstack-management-1"
    "cloudstack-management-2"
    "cloudstack-management-3"
    "cloudstack-mysql-1"
    "cloudstack-mysql-2"
    "cloudstack-mysql-3"
    "cloudstack-haproxy-1"
    "cloudstack-haproxy-2"
)

# If arguments provided, use those as VM names; otherwise destroy all
if [ $# -gt 0 ]; then
    VMS=("$@")
else
    VMS=("${ALL_VMS[@]}")
fi

echo "This will destroy the following VMs:"
for vm in "${VMS[@]}"; do
    if virsh list --all | grep -q "$vm"; then
        echo "  - $vm (found)"
    else
        echo "  - $vm (not found, will skip)"
    fi
done
echo ""

read -p "Are you sure you want to continue? (yes/no): " confirm
if [ "$confirm" != "yes" ]; then
    echo "Aborted."
    exit 0
fi

echo ""
echo "Step 1: Destroying VMs..."
echo "----------------------------------------"

for vm in "${VMS[@]}"; do
    if virsh list --all | grep -q "$vm"; then
        echo "Processing: $vm"
        
        # Stop VM if running
        if virsh list --state-running | grep -q "$vm"; then
            echo "  Stopping VM..."
            virsh destroy "$vm" 2>/dev/null || true
        fi
        
        # Undefine VM
        echo "  Undefining VM..."
        virsh undefine "$vm" --remove-all-storage 2>/dev/null || true
        
        echo "  ✓ $vm destroyed"
    else
        echo "  - $vm not found (skipping)"
    fi
done

echo ""
echo "Step 2: Cleaning up disk images..."
echo "----------------------------------------"

# Determine disk directory
if mountpoint -q /mnt/system_reserved 2>/dev/null; then
    DISK_DIR="/mnt/system_reserved"
else
    DISK_DIR="/var/lib/libvirt/images"
fi

# Remove VM disks
for vm in "${VMS[@]}"; do
    disk="${DISK_DIR}/${vm}.qcow2"
    if [ -f "$disk" ]; then
        echo "  Removing: $disk"
        rm -f "$disk"
    fi
    
    # Remove cloud-init ISO
    iso="${DISK_DIR}/${vm}-cloudinit.iso"
    if [ -f "$iso" ]; then
        echo "  Removing: $iso"
        rm -f "$iso"
    fi
done

echo ""
echo "Step 3: Cleaning up VController state..."
echo "----------------------------------------"

# Remove state file
if [ -f "/var/lib/vcontroller/state.yaml" ]; then
    echo "  Removing state file..."
    rm -f /var/lib/vcontroller/state.yaml
    echo "  ✓ State file removed"
else
    echo "  - State file not found (skipping)"
fi

echo ""
echo "Step 4: Restarting VController service..."
echo "----------------------------------------"

if systemctl is-active --quiet vcontroller; then
    echo "  Restarting vcontroller service..."
    systemctl restart vcontroller
    echo "  ✓ VController restarted"
    echo ""
    echo "  Monitoring logs (Ctrl+C to stop):"
    echo "  $ journalctl -u vcontroller -f"
else
    echo "  - VController service not running"
    echo ""
    echo "  To start VController manually:"
    echo "  $ systemctl start vcontroller"
fi

echo ""
echo "=========================================="
echo "Cleanup Complete!"
echo "=========================================="
echo ""
echo "VMs have been destroyed and state cleared."
echo "VController will automatically recreate VMs based on /etc/cloudstack/config.yaml"
echo ""
echo "To monitor the recreation process:"
echo "  $ journalctl -u vcontroller -f"
echo ""
echo "To check VM status:"
echo "  $ virsh list --all"
echo ""
