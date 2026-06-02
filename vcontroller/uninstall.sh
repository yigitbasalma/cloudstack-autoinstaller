#!/bin/bash
#
# VController Uninstallation Script
#

set -e

echo "=========================================="
echo "VController Uninstallation"
echo "=========================================="
echo ""

# Check if running as root
if [ "$EUID" -ne 0 ]; then 
    echo "Error: This script must be run as root"
    exit 1
fi

# Stop and disable service
echo "[1/4] Stopping VController service..."
systemctl stop vcontroller 2>/dev/null || true
systemctl disable vcontroller 2>/dev/null || true
echo "  Service stopped"

# Remove systemd service
echo "[2/4] Removing systemd service..."
rm -f /etc/systemd/system/vcontroller.service
systemctl daemon-reload
echo "  Service removed"

# Remove installation directory
echo "[3/4] Removing installation files..."
rm -rf /opt/vcontroller
echo "  Installation files removed"

# Ask about data removal
echo "[4/4] Data cleanup..."
read -p "Remove VController data (/var/lib/vcontroller)? [y/N] " -n 1 -r
echo
if [[ $REPLY =~ ^[Yy]$ ]]; then
    rm -rf /var/lib/vcontroller
    echo "  Data removed"
else
    echo "  Data preserved at /var/lib/vcontroller"
fi

read -p "Remove log file (/var/log/vcontroller.log)? [y/N] " -n 1 -r
echo
if [[ $REPLY =~ ^[Yy]$ ]]; then
    rm -f /var/log/vcontroller.log
    echo "  Log removed"
else
    echo "  Log preserved at /var/log/vcontroller.log"
fi

echo ""
echo "=========================================="
echo "Uninstallation Complete!"
echo "=========================================="
echo ""
