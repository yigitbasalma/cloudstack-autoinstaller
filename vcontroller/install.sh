#!/bin/bash
#
# VController Installation Script
#

set -e

echo "=========================================="
echo "VController Installation"
echo "=========================================="
echo ""

# Check if running as root
if [ "$EUID" -ne 0 ]; then 
    echo "Error: This script must be run as root"
    exit 1
fi

# Check dependencies
echo "[1/6] Checking dependencies..."
MISSING_DEPS=()

command -v python3 >/dev/null 2>&1 || MISSING_DEPS+=("python3")
command -v pip3 >/dev/null 2>&1 || MISSING_DEPS+=("python3-pip")
command -v virsh >/dev/null 2>&1 || MISSING_DEPS+=("libvirt-client")
command -v qemu-img >/dev/null 2>&1 || MISSING_DEPS+=("qemu-img")
command -v xorriso >/dev/null 2>&1 || MISSING_DEPS+=("xorriso")
command -v ansible >/dev/null 2>&1 || MISSING_DEPS+=("ansible")
command -v ssh-keygen >/dev/null 2>&1 || MISSING_DEPS+=("openssh")

if [ ${#MISSING_DEPS[@]} -ne 0 ]; then
    echo "Error: Missing dependencies: ${MISSING_DEPS[*]}"
    echo ""
    echo "Install them with:"
    echo "  dnf install -y python3 python3-pip libvirt-client qemu-img xorriso ansible openssh"
    exit 1
fi

echo "  All dependencies found"

# Create installation directory
echo "[2/6] Creating installation directory..."
mkdir -p /opt/vcontroller
cp -r . /opt/vcontroller/
echo "  Installed to /opt/vcontroller"

# Verify playbooks are copied
if [ ! -f /opt/vcontroller/playbooks/mysql-server.yml ]; then
    echo "Warning: Ansible playbooks not found, copying explicitly..."
    mkdir -p /opt/vcontroller/playbooks
    cp playbooks/*.yml /opt/vcontroller/playbooks/ 2>/dev/null || true
fi
echo "  Playbooks verified"

# Install Python dependencies
echo "[3/6] Installing Python dependencies..."
pip3 install -r /opt/vcontroller/requirements.txt
echo "  Python dependencies installed"

# Create required directories
echo "[4/6] Creating required directories..."
mkdir -p /var/lib/vcontroller/images
mkdir -p /var/lib/vcontroller/credentials
mkdir -p /var/log
mkdir -p /etc/cloudstack
mkdir -p /opt/vcontroller/playbooks
echo "  Directories created"

# Set permissions
echo "[5/6] Setting permissions..."
chmod 755 /opt/vcontroller/main.py
chmod 600 /var/lib/vcontroller/credentials 2>/dev/null || true
echo "  Permissions set"

# Install systemd service
echo "[6/6] Installing systemd service..."
cp /opt/vcontroller/vcontroller.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable vcontroller.service
echo "  Systemd service installed and enabled"

echo ""
echo "=========================================="
echo "Installation Complete!"
echo "=========================================="
echo ""
echo "VController has been installed successfully."
echo ""
echo "To start the service:"
echo "  systemctl start vcontroller"
echo ""
echo "To check status:"
echo "  systemctl status vcontroller"
echo ""
echo "To view logs:"
echo "  journalctl -u vcontroller -f"
echo "  tail -f /var/log/vcontroller.log"
echo ""
echo "Configuration file:"
echo "  /etc/cloudstack/config.yaml (created by TUI installer)"
echo ""
echo "Credentials will be stored in:"
echo "  /var/lib/vcontroller/credentials/"
echo ""
