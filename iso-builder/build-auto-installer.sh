#!/bin/bash
#
# CloudStack Auto-Installer ISO Builder
# ESXi-style automated installation - boots, installs to disk, shows TUI
#

set -e

# CloudStack Configuration
CLOUDSTACK_VERSION="${CLOUDSTACK_VERSION:-4.22.1.0}"
CLOUDSTACK_VERSION_SHORT=$(echo "$CLOUDSTACK_VERSION" | cut -d'.' -f1-2)  # Extract major.minor (e.g., 1.2)
CLOUDSTACK_REPO_URL="${CLOUDSTACK_REPO_URL:-http://download.cloudstack.org/centos/9/${CLOUDSTACK_VERSION_SHORT}/}"
SYSTEMVM_URL="http://download.cloudstack.org/systemvm/4.20/systemvmtemplate-4.20.2-x86_64-kvm.qcow2.bz2"

# Configuration
ROCKY_ISO_URL="https://download.rockylinux.org/pub/rocky/9/isos/x86_64/Rocky-9.7-x86_64-minimal.iso"
ROCKY_ISO_NAME="Rocky-9.7-x86_64-minimal.iso"
OUTPUT_ISO="cloudstack-${CLOUDSTACK_VERSION}.iso"
BUILDER_DIR="$(pwd)"
WORK_DIR="$(pwd)/auto-installer-work"
MOUNT_DIR="${WORK_DIR}/mnt"
EXTRACT_DIR="${WORK_DIR}/extract"
REPO_DIR="${EXTRACT_DIR}/Packages"

# Ceph repository URLs
CEPH_x86_64_REPO="https://download.ceph.com/rpm-reef/el9/x86_64/"
CEPH_NOARCH_REPO="https://download.ceph.com/rpm-reef/el9/noarch/"

# Colors
GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
NC='\033[0m'

log() {
    echo -e "${GREEN}[$(date +'%Y-%m-%d %H:%M:%S')]${NC} $1"
}

error() {
    echo -e "${RED}[ERROR]${NC} $1"
    exit 1
}

# Check if running as root
if [ "$EUID" -ne 0 ]; then 
    error "This script must be run as root"
fi

# Check dependencies
log "Checking dependencies..."
MISSING_DEPS=()

command -v xorriso >/dev/null 2>&1 || MISSING_DEPS+=("xorriso")
command -v curl >/dev/null 2>&1 || MISSING_DEPS+=("curl")
command -v createrepo_c >/dev/null 2>&1 || MISSING_DEPS+=("createrepo_c")
command -v dnf >/dev/null 2>&1 || MISSING_DEPS+=("dnf")
command -v repoquery >/dev/null 2>&1 || MISSING_DEPS+=("dnf-plugins-core")
command -v rsync >/dev/null 2>&1 || MISSING_DEPS+=("rsync")
command -v pip >/dev/null 2>&1 || MISSING_DEPS+=("python3-pip")
command -v pkg-config >/dev/null 2>&1 || MISSING_DEPS+=("pkgconf-pkg-config")

if [ ${#MISSING_DEPS[@]} -ne 0 ]; then
    error "Missing dependencies: ${MISSING_DEPS[*]}\nInstall with: dnf config-manager --set-enabled crb && dnf install -y xorriso curl createrepo_c dnf dnf-plugins-core yum-utils rsync python3-pip libvirt-devel pkgconf-pkg-config"
fi

log "All dependencies found"

# Clean up
log "Cleaning up previous builds..."
umount "${MOUNT_DIR}" 2>/dev/null || true
rm -rf "${WORK_DIR}"
mkdir -p "${MOUNT_DIR}" "${EXTRACT_DIR}"

# Download Rocky Linux ISO
if [ ! -f "${ROCKY_ISO_NAME}" ]; then
    log "Downloading Rocky Linux ISO..."
    curl -L -o "${ROCKY_ISO_NAME}" "${ROCKY_ISO_URL}"
fi

# Download Rocky Linux cloud image
CLOUD_IMAGE_URL="https://dl.rockylinux.org/pub/rocky/9/images/x86_64/Rocky-9-GenericCloud-Base.latest.x86_64.qcow2"
CLOUD_IMAGE_NAME="Rocky-9-GenericCloud-Base.latest.x86_64.qcow2"

if [ ! -f "${CLOUD_IMAGE_NAME}" ]; then
    log "Downloading Rocky Linux cloud image..."
    curl -L -o "${CLOUD_IMAGE_NAME}" "${CLOUD_IMAGE_URL}"
fi

log "Cloud image size: $(du -h ${CLOUD_IMAGE_NAME} | cut -f1)"

# Mount original ISO
log "Mounting original ISO..."
mount -o loop "${ROCKY_ISO_NAME}" "${MOUNT_DIR}"

# Extract ISO contents
log "Extracting ISO contents..."
rsync -a "${MOUNT_DIR}/" "${EXTRACT_DIR}/"
chmod -R u+w "${EXTRACT_DIR}"

# Backup original .treeinfo
if [ -f "${MOUNT_DIR}/.treeinfo" ]; then
    cp "${MOUNT_DIR}/.treeinfo" "${EXTRACT_DIR}/.treeinfo.original"
fi

# Unmount original ISO
umount "${MOUNT_DIR}"

# Create Packages directory
log "Creating package repository..."
mkdir -p "${REPO_DIR}"

# Define required packages
REQUIRED_PACKAGES=(
    "python3"
    "python3-pip"
    "createrepo_c"
    "libvirt"
    "libvirt-client"
    "libvirt-daemon"
    "libvirt-daemon-kvm"
    "libvirt-daemon-driver-qemu"
    "libvirt-daemon-driver-network"
    "libvirt-daemon-driver-storage"
    "libvirt-daemon-driver-storage-core"
    "libvirt-daemon-config-network"
    "qemu-kvm"
    "qemu-img"
    "guestfs-tools"
    "NetworkManager"
    "openssh-server"
    "xorriso"
    "ansible-core"
    "curl"
    "wget"
    "vim"
    "net-tools"
    "bind-utils"
    "mysql-server"
    "mysql-selinux"
    "podman"
    "container-selinux"
    "lvm2"
    "cephadm"
    "ceph-common"
    "python3-ceph-argparse"
    "python3-ceph-common"
    "python3-protobuf"
    "ceph-fuse"
    "python3-libvirt"
    "python3-policycoreutils"
    "python3-setools"
    "python3-PyMySQL"
    "policycoreutils-python-utils"
    "java-17-openjdk"
    "java-17-openjdk-headless"
    "chkconfig"
    "ipmitool"
    "tzdata-java"
    # Hypervisor agent packages
    "virt-install"
    "virt-top"
    "virt-viewer"
    "virt-v2v"
    "bridge-utils"
    "edk2-ovmf"
    "libnsl"
    "libnsl2"
    "nfs-utils"
    "libnfsidmap"
    "sssd-nfs-idmap"
    # CloudStack agent dependencies
    "cifs-utils"
    "rsync"
    "sysstat"
    "perl"
    "rng-tools"
    # Locale packages
    "glibc-all-langpacks"
    "glibc-langpack-en"
    "langpacks-en"
    "glibc-devel"
    # HAProxy HA packages
    "haproxy"
    "keepalived"
    # Custom packages
    "redis"
)

# Download packages with dependencies
log "Downloading required packages..."

# Create temporary directory for downloads
DOWNLOAD_DIR="${WORK_DIR}/downloads"
mkdir -p "${DOWNLOAD_DIR}"

# Download packages with all dependencies
log "Downloading packages with all dependencies..."
dnf download \
    --destdir="${DOWNLOAD_DIR}" \
    --resolve \
    --alldeps \
    --releasever=9 \
    --repofrompath=rocky9-baseos,https://dl.rockylinux.org/pub/rocky/9/BaseOS/x86_64/os/ \
    --repofrompath=rocky9-appstream,https://dl.rockylinux.org/pub/rocky/9/AppStream/x86_64/os/ \
    --repofrompath=rocky9-epel,https://dl.fedoraproject.org/pub/epel/9/Everything/x86_64/ \
    --repofrompath=rocky9-ceph,${CEPH_x86_64_REPO} \
    --repofrompath=rocky9-ceph-noarch,${CEPH_NOARCH_REPO} \
    --repo=rocky9-baseos \
    --repo=rocky9-appstream \
    --repo=rocky9-epel \
    --repo=rocky9-ceph \
    --repo=rocky9-ceph-noarch \
    --setopt=install_weak_deps=False \
    --downloadonly \
    "${REQUIRED_PACKAGES[@]}" 2>&1 | tee "${WORK_DIR}/download.log"

DOWNLOAD_EXIT_CODE=$?

# If dnf download fails, try with repotrack as fallback
if [ $DOWNLOAD_EXIT_CODE -ne 0 ]; then
    log "dnf download had issues, trying alternative method..."
    
    # Use repotrack if available
    if command -v repotrack >/dev/null 2>&1; then
        log "Using repotrack to download packages with dependencies..."
        cd "${DOWNLOAD_DIR}"
        for pkg in "${REQUIRED_PACKAGES[@]}"; do
            log "  Downloading $pkg and dependencies..."
            repotrack \
                --repofrompath=rocky9-baseos,https://dl.rockylinux.org/pub/rocky/9/BaseOS/x86_64/os/ \
                --repofrompath=rocky9-appstream,https://dl.rockylinux.org/pub/rocky/9/AppStream/x86_64/os/ \
                --repofrompath=rocky9-epel,https://dl.fedoraproject.org/pub/epel/9/Everything/x86_64/ \
                --repofrompath=rocky9-ceph,${CEPH_x86_64_REPO} \
                --repofrompath=rocky9-ceph-noarch,${CEPH_NOARCH_REPO} \
                --repo=rocky9-baseos \
                --repo=rocky9-appstream \
                --repo=rocky9-epel \
                --repo=rocky9-ceph \
                --repo=rocky9-ceph-noarch \
                "$pkg" 2>&1 | tee -a "${WORK_DIR}/download.log"
        done
        cd "${BUILDER_DIR}"
    else
        log "Warning: Some packages may have failed to download. Installation will continue with available packages."
    fi
fi

# Download CloudStack packages
log "Downloading CloudStack packages..."
CLOUDSTACK_DIR="${WORK_DIR}/cloudstack-packages"
mkdir -p "${CLOUDSTACK_DIR}"

# Download RPMs (only our version, x86_64 and noarch, no src.rpm, exclude baremetal-agent)
log "Fetching CloudStack ${CLOUDSTACK_VERSION} packages from ${CLOUDSTACK_REPO_URL}"
curl -s "${CLOUDSTACK_REPO_URL}" | \
    grep -oP 'href="\K[^"]*\.rpm' | \
    grep -E '\.(x86_64|noarch)\.rpm$' | \
    grep "^cloudstack.*-${CLOUDSTACK_VERSION}.*" | \
    grep -v "baremetal-agent" | \
    while read rpm; do
        log "  Downloading ${rpm}..."
        curl -L -o "${CLOUDSTACK_DIR}/${rpm}" "${CLOUDSTACK_REPO_URL}${rpm}"
    done

# Count CloudStack packages
CLOUDSTACK_COUNT=$(ls -1 "${CLOUDSTACK_DIR}"/*.rpm 2>/dev/null | wc -l)
log "Downloaded ${CLOUDSTACK_COUNT} CloudStack packages"

if [ ${CLOUDSTACK_COUNT} -eq 0 ]; then
    error "No CloudStack packages were downloaded. Check your internet connection and repository URL"
fi

# Download SystemVM template
log "Downloading SystemVM template..."
SYSTEMVM_DIR="${WORK_DIR}/systemvm"
mkdir -p "${SYSTEMVM_DIR}"

curl -L -o "${SYSTEMVM_DIR}/systemvm-kvm-${CLOUDSTACK_VERSION_SHORT}.qcow2" "${SYSTEMVM_URL}"

if [ ! -f "${SYSTEMVM_DIR}/systemvm-kvm-${CLOUDSTACK_VERSION_SHORT}.qcow2" ]; then
    error "Failed to download SystemVM template"
fi

SYSTEMVM_SIZE=$(du -h "${SYSTEMVM_DIR}/systemvm-kvm-${CLOUDSTACK_VERSION_SHORT}.qcow2" | cut -f1)
log "Downloaded SystemVM template (${SYSTEMVM_SIZE})"

# Download CloudMonkey (cmk) CLI for zone configuration
log "Downloading CloudMonkey (cmk)..."
CMK_VERSION="6.4.0"
CMK_URL="https://github.com/apache/cloudstack-cloudmonkey/releases/download/${CMK_VERSION}/cmk.linux.x86-64"
CMK_DIR="${WORK_DIR}/cmk"
mkdir -p "${CMK_DIR}"
curl -L -o "${CMK_DIR}/cmk" "${CMK_URL}"
chmod +x "${CMK_DIR}/cmk"
if [ -f "${CMK_DIR}/cmk" ]; then
    log "Downloaded CloudMonkey ${CMK_VERSION}"
else
    log "WARNING: Failed to download CloudMonkey — cloudstack-configure-zone will not work"
fi

# Move downloaded packages to repository
log "Moving packages to repository..."
mv "${DOWNLOAD_DIR}"/*.rpm "${REPO_DIR}/" 2>/dev/null || true
mv "${CLOUDSTACK_DIR}"/*.rpm "${REPO_DIR}/" 2>/dev/null || true

# Count packages
PACKAGE_COUNT=$(ls -1 "${REPO_DIR}"/*.rpm 2>/dev/null | wc -l)
log "Downloaded ${PACKAGE_COUNT} packages"

if [ ${PACKAGE_COUNT} -eq 0 ]; then
    error "No packages were downloaded. Check your internet connection and ${WORK_DIR}/download.log"
fi

# Create repository metadata
log "Creating repository metadata..."
createrepo_c "${REPO_DIR}"

# Save package list for installation
log "Saving package list..."
printf '%s\n' "${REQUIRED_PACKAGES[@]}" > "${EXTRACT_DIR}/required-packages.txt"

# Download Python packages (wheels) for offline installation
log "Downloading Python packages..."
PYTHON_WHEELS_DIR="${EXTRACT_DIR}/python-wheels"
mkdir -p "${PYTHON_WHEELS_DIR}"

pip3 download --dest "${PYTHON_WHEELS_DIR}" \
    PyYAML \
    watchdog \
    psutil \
    jinja2 \
    firewall \
    libvirt-python 2>&1 | tee "${WORK_DIR}/pip-download.log"

WHEEL_COUNT=$(ls -1 "${PYTHON_WHEELS_DIR}"/*.whl 2>/dev/null | wc -l)
WHEEL_COUNT=$((WHEEL_COUNT + $(ls -1 "${PYTHON_WHEELS_DIR}"/*.tar.gz 2>/dev/null | wc -l)))
log "Downloaded ${WHEEL_COUNT} Python packages"

# Download Ansible collections for offline installation
log "Downloading Ansible collections..."
ANSIBLE_COLLECTIONS_DIR="${EXTRACT_DIR}/ansible-collections"
mkdir -p "${ANSIBLE_COLLECTIONS_DIR}"

# Download community.mysql collection
ansible-galaxy collection download community.mysql community.general ansible.posix -p "${ANSIBLE_COLLECTIONS_DIR}" 2>&1 | tee "${WORK_DIR}/ansible-download.log"

if [ $? -eq 0 ]; then
    COLLECTION_COUNT=$(ls -1 "${ANSIBLE_COLLECTIONS_DIR}"/*.tar.gz 2>/dev/null | wc -l)
    log "Downloaded ${COLLECTION_COUNT} Ansible collections"
else
    log "Warning: Failed to download Ansible collections"
fi

# Don't modify .treeinfo - keep the original from Rocky Linux
# The original .treeinfo is already copied and should work
log "Using original .treeinfo from Rocky Linux ISO"

# Generate SSH key pair for inter-node passwordless communication.
# This key is baked into the ISO so every host installed from it shares
# the same identity.  The public key is also added to authorized_keys
# during kickstart, enabling immediate passwordless SSH between nodes.
log "Generating vcontroller SSH key pair for the ISO..."
SSH_KEY_DIR="${EXTRACT_DIR}/vcontroller-ssh"
mkdir -p "${SSH_KEY_DIR}"
ssh-keygen -t rsa -b 4096 -f "${SSH_KEY_DIR}/vcontroller_rsa" -N '' -C 'vcontroller@cloudstack'
chmod 600 "${SSH_KEY_DIR}/vcontroller_rsa"
chmod 644 "${SSH_KEY_DIR}/vcontroller_rsa.pub"
log "✓ SSH key pair generated and placed on ISO"

# Create automated kickstart file
log "Creating automated kickstart..."
cat > "${EXTRACT_DIR}/ks.cfg" << 'KICKSTART'
#version=RHEL9
# CloudStack Auto-Installer Kickstart
# Automated installation - no user interaction

# Use text mode
text

# Use CDROM installation
cdrom

# System language
lang en_US.UTF-8

# Keyboard layout
keyboard --vckeymap=us --xlayouts='us'

# Network - no automatic configuration; TUI will configure networking later
network --device=link --onboot=no --no-activate --hostname=cloudstack-installer

# Root password
rootpw --plaintext cloudstack

# System timezone
timezone UTC --utc

# Disable SELinux
selinux --disabled

# Pre-installation script - detect installation disk dynamically
%pre --log=/tmp/ks-pre.log
#!/bin/bash

echo "=========================================="
echo "CloudStack Installer - Disk Detection"
echo "=========================================="
echo ""

# Function to get disk size in GB
get_disk_size_gb() {
    local disk=$1
    local size_bytes=$(lsblk -bno SIZE "/dev/$disk" 2>/dev/null)
    if [ -n "$size_bytes" ]; then
        echo $((size_bytes / 1024 / 1024 / 1024))
    else
        echo 0
    fi
}

# Function to check if disk is removable (USB)
is_removable() {
    local disk=$1
    local removable=$(cat /sys/block/$disk/removable 2>/dev/null)
    [ "$removable" = "1" ]
}

# Find all non-removable disks
echo "Scanning for available disks..."
AVAILABLE_DISKS=()
for disk in $(lsblk -ndo NAME -e 7,11 | grep -v loop | grep -v sr); do
    # Skip removable devices (USB)
    if is_removable "$disk"; then
        echo "  Skipping $disk (removable device)"
        continue
    fi
    
    # Get disk size
    SIZE_GB=$(get_disk_size_gb "$disk")
    
    # Skip disks smaller than 20GB (too small for OS)
    if [ "$SIZE_GB" -lt 20 ]; then
        echo "  Skipping $disk (too small: ${SIZE_GB}GB)"
        continue
    fi
    
    AVAILABLE_DISKS+=("$disk:$SIZE_GB")
    echo "  Found: $disk (${SIZE_GB}GB)"
done

echo ""
echo "Available disks: ${#AVAILABLE_DISKS[@]}"

# Select installation disk using priority logic
INSTALL_DISK=""

if [ ${#AVAILABLE_DISKS[@]} -eq 0 ]; then
    echo "ERROR: No suitable disks found!"
    echo "Falling back to sda..."
    INSTALL_DISK="sda"
elif [ ${#AVAILABLE_DISKS[@]} -eq 1 ]; then
    # Only one disk - use it
    INSTALL_DISK=$(echo "${AVAILABLE_DISKS[0]}" | cut -d: -f1)
    echo "Single disk detected: $INSTALL_DISK"
else
    # Multiple disks - use smallest (likely OS disk, not data disk)
    echo "Multiple disks detected - selecting smallest..."
    SMALLEST_DISK=""
    SMALLEST_SIZE=999999
    
    for disk_info in "${AVAILABLE_DISKS[@]}"; do
        disk=$(echo "$disk_info" | cut -d: -f1)
        size=$(echo "$disk_info" | cut -d: -f2)
        
        if [ "$size" -lt "$SMALLEST_SIZE" ]; then
            SMALLEST_SIZE=$size
            SMALLEST_DISK=$disk
        fi
    done
    
    INSTALL_DISK=$SMALLEST_DISK
    echo "Selected smallest disk: $INSTALL_DISK (${SMALLEST_SIZE}GB)"
fi

# Verify selected disk exists
if [ ! -b "/dev/$INSTALL_DISK" ]; then
    echo "ERROR: Selected disk /dev/$INSTALL_DISK does not exist!"
    echo "Falling back to first available disk..."
    INSTALL_DISK=$(lsblk -ndo NAME -e 7,11 | grep -v loop | grep -v sr | head -1)
fi

echo ""
echo "=========================================="
echo "INSTALLATION DISK: /dev/$INSTALL_DISK"
echo "=========================================="
echo ""
echo "WARNING: All data on /dev/$INSTALL_DISK will be ERASED!"
echo ""
echo "Other disks will NOT be modified and can be used for:"
echo "  - Ceph storage (OSD disks)"
echo "  - Additional storage"
echo "  - Data volumes"
echo ""
echo "Installation will begin in 5 seconds..."
echo "Press Ctrl+C to cancel (if in manual mode)"
echo ""

# Wait 5 seconds (gives user time to see the message)
sleep 5

# Create dynamic partitioning configuration
# Detect firmware type (UEFI vs BIOS) and partition accordingly
if [ -d /sys/firmware/efi ]; then
    echo "UEFI firmware detected — creating GPT partition layout with ESP"
    cat > /tmp/part-include << EOF
# Dynamic disk selection - detected: $INSTALL_DISK (UEFI mode)
ignoredisk --only-use=$INSTALL_DISK
clearpart --all --initlabel --drives=$INSTALL_DISK
bootloader --boot-drive=$INSTALL_DISK --timeout=1
part /boot/efi --fstype=efi --size=600 --ondisk=$INSTALL_DISK
part /boot --fstype=xfs --size=1024 --ondisk=$INSTALL_DISK
part swap --fstype=swap --size=4096 --ondisk=$INSTALL_DISK
part / --fstype=xfs --size=1 --grow --ondisk=$INSTALL_DISK
EOF
else
    echo "BIOS firmware detected — creating MBR partition layout"
    cat > /tmp/part-include << EOF
# Dynamic disk selection - detected: $INSTALL_DISK (BIOS mode)
ignoredisk --only-use=$INSTALL_DISK
clearpart --all --initlabel --drives=$INSTALL_DISK
bootloader --location=mbr --boot-drive=$INSTALL_DISK --timeout=1
part /boot --fstype=xfs --size=1024 --ondisk=$INSTALL_DISK
part swap --fstype=swap --size=4096 --ondisk=$INSTALL_DISK
part / --fstype=xfs --size=1 --grow --ondisk=$INSTALL_DISK
EOF
fi

echo "Partitioning configuration created for $INSTALL_DISK"
echo ""

%end

# Include dynamic partitioning configuration
%include /tmp/part-include

# Don't run the Setup Agent on first boot
firstboot --disable

# Accept EULA
eula --agreed

# Disable initial setup
services --disabled="initial-setup,initial-setup-graphical"

# Reboot after installation
reboot

# Package selection - minimal + required packages
%packages
@core
python3
curl
openssh-server
-plymouth
-initial-setup
%end

# Post-installation script (nochroot - runs before chroot)
%post --nochroot --log=/mnt/sysimage/root/ks-post-nochroot.log

# Copy all RPMs from ISO to installed system (for installation)
echo "Copying packages from ISO to installed system..."
mkdir -p /mnt/sysimage/root/rpms
if [ -d /run/install/repo/Packages ]; then
    cp /run/install/repo/Packages/*.rpm /mnt/sysimage/root/rpms/ 2>/dev/null || true
    echo "Copied $(ls /mnt/sysimage/root/rpms/*.rpm 2>/dev/null | wc -l) RPM packages"
fi

# Copy packages to offline-packages directory (for VM provisioning)
echo "Copying packages to offline-packages directory..."
mkdir -p /mnt/sysimage/var/lib/vcontroller/offline-packages
if [ -d /run/install/repo/Packages ]; then
    cp /run/install/repo/Packages/*.rpm /mnt/sysimage/var/lib/vcontroller/offline-packages/ 2>/dev/null || true
    # Copy cloudstack-specific packages from subdirectory
    if [ -d /run/install/repo/Packages/cloudstack ]; then
        cp /run/install/repo/Packages/cloudstack/*.rpm /mnt/sysimage/var/lib/vcontroller/offline-packages/ 2>/dev/null || true
    fi
    # Copy repository metadata (repodata directory)
    if [ -d /run/install/repo/Packages/repodata ]; then
        cp -r /run/install/repo/Packages/repodata /mnt/sysimage/var/lib/vcontroller/offline-packages/ 2>/dev/null || true
        echo "Copied repository metadata"
    fi
    echo "Copied \$(ls /mnt/sysimage/var/lib/vcontroller/offline-packages/*.rpm 2>/dev/null | wc -l) RPM packages to offline-packages"
fi

# Copy package list from ISO to installed system
echo "Copying package list from ISO to installed system..."
if [ -f /run/install/repo/required-packages.txt ]; then
    cp /run/install/repo/required-packages.txt /mnt/sysimage/root/required-packages.txt 2>/dev/null || true
    echo "Copied package list"
fi

# Copy Python wheels from ISO to installed system
echo "Copying Python packages from ISO to installed system..."
mkdir -p /mnt/sysimage/root/python-wheels
if [ -d /run/install/repo/python-wheels ]; then
    cp /run/install/repo/python-wheels/* /mnt/sysimage/root/python-wheels/ 2>/dev/null || true
    echo "Copied $(ls /mnt/sysimage/root/python-wheels/* 2>/dev/null | wc -l) Python packages"
fi

# Copy Ansible collections from ISO to installed system
echo "Copying Ansible collections from ISO to installed system..."
mkdir -p /mnt/sysimage/root/ansible-collections
if [ -d /run/install/repo/ansible-collections ]; then
    cp /run/install/repo/ansible-collections/* /mnt/sysimage/root/ansible-collections/ 2>/dev/null || true
    echo "Copied $(ls /mnt/sysimage/root/ansible-collections/* 2>/dev/null | wc -l) Ansible collections"
fi

# Copy cloud image from ISO to installed system
echo "Copying cloud image from ISO to installed system..."
mkdir -p /mnt/sysimage/opt/machine-images
if [ -d /run/install/repo/machine-images ]; then
    cp /run/install/repo/machine-images/*.qcow2 /mnt/sysimage/opt/machine-images/ 2>/dev/null || true
    echo "Copied cloud image to /opt/machine-images/"
fi

# Copy SystemVM template from ISO to installed system
echo "Copying SystemVM template from ISO to installed system..."
mkdir -p /mnt/sysimage/var/lib/vcontroller/systemvm
if [ -d /run/install/repo/systemvm ]; then
    cp /run/install/repo/systemvm/*.qcow2 /mnt/sysimage/var/lib/vcontroller/systemvm/ 2>/dev/null || true
    echo "Copied SystemVM template to /var/lib/vcontroller/systemvm/"
fi

# Install CloudMonkey (cmk) binary from ISO
echo "Installing CloudMonkey (cmk) from ISO..."
if [ -d /run/install/repo/cmk ] && [ -f /run/install/repo/cmk/cmk ]; then
    cp /run/install/repo/cmk/cmk /mnt/sysimage/usr/local/bin/cmk
    chmod 755 /mnt/sysimage/usr/local/bin/cmk
    echo "Installed CloudMonkey to /usr/local/bin/cmk"
else
    echo "WARNING: CloudMonkey binary not found on ISO"
fi

# Copy vcontroller SSH key pair from ISO to installed system
# This key is identical on every host built from this ISO, enabling
# passwordless SSH between all cluster nodes for Ceph expansion etc.
echo "Copying vcontroller SSH key pair from ISO to installed system..."
mkdir -p /mnt/sysimage/var/lib/vcontroller/credentials
if [ -d /run/install/repo/vcontroller-ssh ]; then
    cp /run/install/repo/vcontroller-ssh/vcontroller_rsa     /mnt/sysimage/var/lib/vcontroller/credentials/vcontroller_rsa
    cp /run/install/repo/vcontroller-ssh/vcontroller_rsa.pub /mnt/sysimage/var/lib/vcontroller/credentials/vcontroller_rsa.pub
    chmod 600 /mnt/sysimage/var/lib/vcontroller/credentials/vcontroller_rsa
    chmod 644 /mnt/sysimage/var/lib/vcontroller/credentials/vcontroller_rsa.pub
    echo "✓ Copied vcontroller SSH key pair to /var/lib/vcontroller/credentials/"
else
    echo "WARNING: vcontroller-ssh directory not found on ISO"
fi

%end

# Post-installation script (chroot - runs in installed system)
%post --log=/root/ks-post.log

# Set locale to UTF-8 (required by Ansible)
echo "Setting locale to UTF-8..."
localectl set-locale LANG=en_US.UTF-8
echo 'LANG=en_US.UTF-8' > /etc/locale.conf
echo 'LC_ALL=en_US.UTF-8' >> /etc/locale.conf
export LANG=en_US.UTF-8
export LC_ALL=en_US.UTF-8

# Suppress console messages to keep TUI clean
echo "Configuring console message suppression..."

# 1. Add 'quiet' to kernel parameters
if [ -f /etc/default/grub ]; then
    # Add quiet to GRUB_CMDLINE_LINUX if not already present
    if ! grep -q "quiet" /etc/default/grub; then
        sed -i 's/GRUB_CMDLINE_LINUX="/GRUB_CMDLINE_LINUX="quiet /' /etc/default/grub
    fi
    # Regenerate grub config
    grub2-mkconfig -o /boot/grub2/grub.cfg 2>/dev/null || true
fi

# 2. Set console log level to only show critical messages
echo "kernel.printk = 1 1 1 1" >> /etc/sysctl.conf

# 3. Disable console messages on tty1
cat > /etc/systemd/system/disable-console-messages.service << 'CONSOLE_SERVICE'
[Unit]
Description=Disable Console Messages on TTY1
After=systemd-journald.service
Before=cloudstack-tui.service

[Service]
Type=oneshot
ExecStart=/usr/bin/dmesg -n 1
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
CONSOLE_SERVICE

systemctl enable disable-console-messages.service

# 4. Configure systemd to not forward to console
mkdir -p /etc/systemd/journald.conf.d
cat > /etc/systemd/journald.conf.d/no-console.conf << 'JOURNALD_CONF'
[Journal]
ForwardToConsole=no
MaxLevelConsole=emerg
JOURNALD_CONF

# Disable all external repositories for offline installation
echo "Disabling external repositories..."
mkdir -p /etc/yum.repos.d/backup
mv /etc/yum.repos.d/*.repo /etc/yum.repos.d/backup/ 2>/dev/null || true

# Create local-only repository configuration
cat > /etc/yum.repos.d/local-only.repo << 'LOCAL_REPO'
# Local packages only - no internet required
# All packages are pre-installed from ISO
LOCAL_REPO

# Configure local repository (metadata created during ISO build and copied)
echo "Configuring local repository..."
cat > /etc/yum.repos.d/local-offline.repo << 'OFFLINE_REPO'
[local-offline]
name=Local Offline Repository
baseurl=file:///var/lib/vcontroller/offline-packages
enabled=1
gpgcheck=0
OFFLINE_REPO

# Install packages from local repository
if [ -d /root/rpms ]; then
    echo "Installing system packages from local repository..."
    
    # First, update glibc and core system packages to match offline repo versions
    echo "Updating core system packages..."
    dnf update -y --allowerasing --disablerepo='*' --enablerepo=local-offline \
        glibc \
        glibc-common \
        glibc-all-langpacks \
        glibc-gconv-extra \
        glibc-devel \
        2>&1 | tee /root/glibc-update.log || true
    
    # Reinstall locale packages (--allowerasing may have removed glibc-all-langpacks)
    echo "Ensuring locale packages are installed..."
    dnf install -y --allowerasing --disablerepo='*' --enablerepo=local-offline \
        glibc-all-langpacks \
        glibc-langpack-en \
        langpacks-en \
        2>&1 || true
    
    # Regenerate locale
    localedef -i en_US -f UTF-8 en_US.UTF-8 2>/dev/null || true
    
    # Install system packages using local repository (with all dependencies)
    dnf install -y --allowerasing --disablerepo='*' --enablerepo=local-offline \
        python3 \
        python3-pip \
        libvirt \
        libvirt-client \
        libvirt-daemon \
        libvirt-daemon-kvm \
        libvirt-daemon-driver-qemu \
        libvirt-daemon-driver-network \
        libvirt-daemon-driver-storage \
        libvirt-daemon-driver-storage-core \
        qemu-kvm \
        qemu-img \
        guestfs-tools \
        xorriso \
        ansible-core \
        curl \
        wget \
        vim \
        net-tools \
        bind-utils \
        mysql-server \
        podman \
        lvm2 \
        cephadm \
        ceph-common \
        python3-ceph-argparse \
        python3-ceph-common \
        ceph-fuse \
        python3-libvirt \
        python3-policycoreutils \
        python3-setools \
        policycoreutils-python-utils \
        cifs-utils \
        rsync \
        sysstat \
        nfs-utils \
        perl \
        rng-tools \
        2>&1 | tee /root/package-install.log
    
    # Clean up RPMs from /root (they're in /var/lib/vcontroller/offline-packages)
    rm -rf /root/rpms
fi

# Install Ansible collections (offline)
if [ -d /root/ansible-collections ]; then
    echo "Installing Ansible collections..."
    for collection in /root/ansible-collections/*.tar.gz; do
        if [ -f "$collection" ]; then
            ansible-galaxy collection install "$collection" -p /usr/share/ansible/collections/ || echo "Warning: Failed to install $(basename $collection)"
        fi
    done
    
    # Clean up
    rm -rf /root/ansible-collections
else
    echo "Warning: /root/ansible-collections directory not found"
fi

# Install Python packages from copied wheels (fully offline)
if [ -d /root/python-wheels ]; then
    echo "Installing Python packages from wheels..."
    
    pip3 install --no-index --find-links /root/python-wheels/ PyYAML watchdog psutil libvirt-python jinja2 firewall
    
    # Verify installations
    echo "Verifying Python packages..."
    pip3 list | grep -E "PyYAML|watchdog|psutil|libvirt"
    
    # Clean up wheels
    rm -rf /root/python-wheels
else
    echo "Warning: /root/python-wheels directory not found"
fi

# Create directory structure
mkdir -p /opt/cloudstack-installer/{tui,vcontroller}
mkdir -p /etc/cloudstack

# Install VController service
cat > /etc/systemd/system/vcontroller.service << 'VCONTROLLER_SERVICE'
[Unit]
Description=VController - VM Provisioner
After=network.target libvirtd.service
Wants=libvirtd.service

[Service]
Type=simple
User=root
Group=root
WorkingDirectory=/opt/cloudstack-installer/vcontroller
ExecStart=/usr/bin/python3 /opt/cloudstack-installer/vcontroller/main.py
Restart=always
RestartSec=10
StandardOutput=journal
StandardError=journal

# Security settings
NoNewPrivileges=false
PrivateTmp=true

# Environment
Environment="PYTHONUNBUFFERED=1"
Environment="PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
Environment="LANG=en_US.UTF-8"
Environment="LC_ALL=en_US.UTF-8"

# Resource limits
LimitNOFILE=65536
LimitNPROC=4096

[Install]
WantedBy=multi-user.target
VCONTROLLER_SERVICE

# Enable services (they will start when config file exists)
systemctl enable vcontroller.service

# Create state directories
mkdir -p /var/lib/cloudstack
mkdir -p /var/lib/vcontroller
mkdir -p /etc/cloudstack
mkdir -p /var/log

# Create placeholder for tools (will be copied from ISO on first boot)
cat > /usr/local/bin/install-cloudstack-tools << 'INSTALL_TOOLS'
#!/bin/bash
# Install tools from ISO

# Check if already installed
if [ -f /opt/cloudstack-installer/.installed ]; then
    exit 0
fi

# Try to find and mount the ISO
for dev in /dev/sr0 /dev/cdrom /dev/dvd; do
    if [ -b "$dev" ]; then
        mount "$dev" /mnt 2>/dev/null && break
    fi
done

# Copy tools if ISO is mounted
if mountpoint -q /mnt && [ -d /mnt/cloudstack-installer ]; then
    cp -r /mnt/cloudstack-installer/* /opt/cloudstack-installer/
    touch /opt/cloudstack-installer/.installed
    umount /mnt 2>/dev/null || true
fi

# Install admin scripts to /usr/sbin
VCONTROLLER_DIR="/opt/cloudstack-installer/vcontroller"
if [ -d "$VCONTROLLER_DIR" ]; then
    for script in graceful-shutdown.sh destroy-vms.sh migrate-infra-vms.sh failover-coordinator.sh shutdown-guard.sh configure-zone.sh vm-distribution.sh; do
        if [ -f "$VCONTROLLER_DIR/$script" ]; then
            install -m 0755 "$VCONTROLLER_DIR/$script" "/usr/sbin/cloudstack-${script%.sh}"
        fi
    done

    # Install shutdown/reboot guards so operators are warned to use
    # cloudstack-graceful-shutdown instead of raw shutdown/reboot.
    if [ -f /usr/sbin/cloudstack-shutdown-guard ]; then
        /usr/sbin/cloudstack-shutdown-guard install
    fi

    # Copy region.yml example to /opt/customer if not already present
    mkdir -p /opt/customer
    if [ ! -f /opt/customer/region.yml ] && [ -f "$VCONTROLLER_DIR/templates/region.yml.example" ]; then
        cp "$VCONTROLLER_DIR/templates/region.yml.example" /opt/customer/region.yml.example
    fi
fi
INSTALL_TOOLS

chmod +x /usr/local/bin/install-cloudstack-tools

# Create TUI launcher
cat > /usr/local/bin/cloudstack-tui << 'TUI_LAUNCHER'
#!/bin/bash
# TUI Launcher
# This script runs as the sole owner of tty1 (getty is masked).
# systemd provides stdin/stdout on the TTY via StandardInput=tty.

LOG=/var/log/cloudstack-tui-launcher.log

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*" >> "$LOG"; }

log "TUI launcher starting"

# Ensure tools are installed
/usr/local/bin/install-cloudstack-tools >> "$LOG" 2>&1

# Show installation progress if first boot
if [ ! -f /opt/cloudstack-installer/.installed ]; then
    clear
    cat << 'BANNER'
╔════════════════════════════════════════════════════════════╗
║                                                            ║
║          Installer                                         ║
║          Installation Complete                             ║
║                                                            ║
║          Initializing system...                            ║
║                                                            ║
╚════════════════════════════════════════════════════════════╝
BANNER
    sleep 3
    /usr/local/bin/install-cloudstack-tools >> "$LOG" 2>&1
fi

clear
cat << 'BANNER'
╔════════════════════════════════════════════════════════════╗
║                                                            ║
║          Automated Installer                               ║
║                                                            ║
║          Starting Configuration Wizard...                  ║
║                                                            ║
╚════════════════════════════════════════════════════════════╝

BANNER

sleep 2

# Start TUI — curses uses the TTY provided by systemd
cd /opt/cloudstack-installer/tui
log "Launching python3 main.py"
exec python3 main.py 2>/var/log/cloudstack-tui-errors.log
TUI_LAUNCHER

chmod +x /usr/local/bin/cloudstack-tui

# Create systemd service for TUI auto-launch
# This replaces getty on tty1 entirely — no TTY contention.
cat > /etc/systemd/system/cloudstack-tui.service << 'TUI_SERVICE'
[Unit]
Description=TUI Auto-launcher
After=systemd-user-sessions.service systemd-logind.service
Conflicts=getty@tty1.service
ConditionPathExists=/usr/local/bin/cloudstack-tui

[Service]
Type=simple
ExecStart=/usr/local/bin/cloudstack-tui
StandardInput=tty
StandardOutput=tty
StandardError=journal
TTYPath=/dev/tty1
TTYReset=yes
TTYVHangup=yes
TTYVTDisallocate=no
UtmpIdentifier=tty1
Restart=always
RestartSec=5
StartLimitIntervalSec=120
StartLimitBurst=10
SyslogIdentifier=cloudstack-tui

[Install]
WantedBy=multi-user.target
TUI_SERVICE

# Enable TUI service
systemctl enable cloudstack-tui.service

# Disable getty on tty1 — the TUI service owns it now
systemctl disable getty@tty1.service 2>/dev/null || true
systemctl mask getty@tty1.service

# Remove the autologin override since we no longer use getty on tty1
rm -rf /etc/systemd/system/getty@tty1.service.d

# Disable other TTYs (only tty1 with TUI)
for i in {2..6}; do
    systemctl mask getty@tty${i}.service
done

# Enable SSH for remote access
systemctl enable sshd

# Configure SSH
sed -i 's/#PermitRootLogin.*/PermitRootLogin yes/' /etc/ssh/sshd_config
echo "PermitRootLogin yes" >> /etc/ssh/sshd_config

# Set up authorized_keys from the baked-in vcontroller public key.
# The key pair was generated at ISO build time and is identical on every
# host, so all nodes can SSH to each other without passwords.
echo "Installing vcontroller public key into authorized_keys..."
CRED_DIR="/var/lib/vcontroller/credentials"
if [ -f "${CRED_DIR}/vcontroller_rsa.pub" ]; then
    mkdir -p /root/.ssh
    chmod 700 /root/.ssh
    cat "${CRED_DIR}/vcontroller_rsa.pub" >> /root/.ssh/authorized_keys
    chmod 600 /root/.ssh/authorized_keys
    echo "  ✓ vcontroller public key added to /root/.ssh/authorized_keys"

    # Configure SSH client to use vcontroller_rsa by default for all
    # outgoing connections.  This means any 'ssh' command on the host
    # automatically uses the shared cluster key without needing -i.
    cat >> /root/.ssh/config << SSHCFG
# vcontroller-managed
Host *
    IdentityFile ${CRED_DIR}/vcontroller_rsa
    StrictHostKeyChecking accept-new
    UserKnownHostsFile ${CRED_DIR}/known_hosts
# vcontroller-managed-end
SSHCFG
    chmod 600 /root/.ssh/config
    echo "  ✓ SSH client config installed (/root/.ssh/config)"
else
    echo "  WARNING: ${CRED_DIR}/vcontroller_rsa.pub not found, skipping authorized_keys"
fi

# Set locale in profile for all users
cat >> /etc/profile.d/locale.sh << 'LOCALE_PROFILE'
export LANG=en_US.UTF-8
export LC_ALL=en_US.UTF-8
LOCALE_PROFILE
chmod +x /etc/profile.d/locale.sh

# Set locale in bashrc for root
cat >> /root/.bashrc << 'BASHRC_LOCALE'
export LANG=en_US.UTF-8
export LC_ALL=en_US.UTF-8
BASHRC_LOCALE

# Enable NetworkManager
systemctl enable NetworkManager

# Enable libvirtd
systemctl enable libvirtd

# Create MOTD for SSH users
cat > /etc/motd << 'MOTD'
╔════════════════════════════════════════════════════════════╗
║                                                            ║
║          Installer - SSH Access                            ║
║                                                            ║
║  The TUI is running on the console (tty1)                  ║
║                                                            ║
║  Useful commands:                                          ║
║    systemctl status cloudstack-tui                            ║
║    journalctl -u cloudstack-tui -f                            ║
║    cat /etc/cloudstack/config.yaml                            ║
║    systemctl restart cloudstack-tui                           ║
║                                                            ║
╚════════════════════════════════════════════════════════════╝

MOTD

# Disable unnecessary services
systemctl disable firewalld 2>/dev/null || true

# Set hostname
hostnamectl set-hostname cloudstack-installer

# Create README
cat > /root/README.txt << 'README'
Auto-Installer
==========================

This system has been automatically installed and configured.

Console Access:
- The TUI runs automatically on the main console (tty1)
- No login required on console
- TUI starts automatically on boot

SSH Access:
- Username: root
- Password: cloudstack
- Connect: ssh root@<ip-address>

Configuration:
- Configuration saved to: /etc/cloudstack/config.yaml
- Tools location: /opt/cloudstack-installer/

Services:
- cloudstack-tui: TUI interface
- vcontroller: VM provisioning (after configuration)

Logs:
- TUI: journalctl -u cloudstack-tui -f
- VController: /var/log/vcontroller.log

To restart TUI:
- systemctl restart cloudstack-tui

README

# Ensure tools directory exists
mkdir -p /opt/cloudstack-installer

echo "Post-installation complete"

%end
KICKSTART

log "✓ Kickstart file created with cloudstack configuration"

# Copy CloudStack tools to ISO
log "Copying installer tools..."
mkdir -p "${EXTRACT_DIR}/cloudstack-installer"

# Get script directory
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

log "Script directory: ${SCRIPT_DIR}"
log "Project root: ${PROJECT_ROOT}"

if [ -d "${PROJECT_ROOT}/tui" ]; then
    cp -r "${PROJECT_ROOT}/tui" "${EXTRACT_DIR}/cloudstack-installer/"
    log "✓ Copied TUI"
else
    error "TUI directory not found at ${PROJECT_ROOT}/tui"
fi

if [ -d "${PROJECT_ROOT}/vcontroller" ]; then
    cp -r "${PROJECT_ROOT}/vcontroller" "${EXTRACT_DIR}/cloudstack-installer/"
    log "✓ Copied VController"
else
    error "VController directory not found at ${PROJECT_ROOT}/vcontroller"
fi

# Copy cloud image to ISO
log "Copying Rocky Linux cloud image to ISO..."
mkdir -p "${EXTRACT_DIR}/machine-images"
if [ -f "${BUILDER_DIR}/${CLOUD_IMAGE_NAME}" ]; then
    cp "${BUILDER_DIR}/${CLOUD_IMAGE_NAME}" "${EXTRACT_DIR}/machine-images/"
    log "✓ Copied cloud image ($(du -h ${BUILDER_DIR}/${CLOUD_IMAGE_NAME} | cut -f1))"
else
    error "Cloud image not found: ${BUILDER_DIR}/${CLOUD_IMAGE_NAME}"
fi

# Copy SystemVM template to ISO
log "Copying SystemVM template to ISO..."
mkdir -p "${EXTRACT_DIR}/systemvm"
if [ -f "${SYSTEMVM_DIR}/systemvm-kvm-${CLOUDSTACK_VERSION_SHORT}.qcow2" ]; then
    cp "${SYSTEMVM_DIR}/systemvm-kvm-${CLOUDSTACK_VERSION_SHORT}.qcow2" "${EXTRACT_DIR}/systemvm/"
    log "✓ Copied SystemVM template (${SYSTEMVM_SIZE})"
else
    error "SystemVM template not found"
fi

# Copy CloudMonkey binary to ISO
log "Copying CloudMonkey (cmk) to ISO..."
mkdir -p "${EXTRACT_DIR}/cmk"
if [ -f "${CMK_DIR}/cmk" ]; then
    cp "${CMK_DIR}/cmk" "${EXTRACT_DIR}/cmk/"
    log "✓ Copied CloudMonkey binary"
else
    log "WARNING: CloudMonkey binary not found — cloudstack-configure-zone will not work"
fi

# Verify files were copied
log "Verifying copied files..."
ls -la "${EXTRACT_DIR}/cloudstack-installer/"
ls -la "${EXTRACT_DIR}/machine-images/"

# Create installation info file
cat > "${EXTRACT_DIR}/cloudstack-installer/README.txt" << README
CloudStack Auto-Installer
==========================

This ISO will automatically:
1. Install Rocky Linux 9 to disk
2. Install all required packages
3. Configure the system
4. Boot into CloudStack TUI

No user interaction required during installation.

Installation takes approximately 10-15 minutes.

After installation:
- Console: CloudStack TUI (auto-starts)
- SSH: root@<ip> (password: cloudstack)

README

# Modify isolinux.cfg for automated installation
log "Configuring automated boot..."
cat > "${EXTRACT_DIR}/isolinux/isolinux.cfg" << ISOLINUX
default vesamenu.c32
timeout 10
prompt 0

menu clear
menu title CloudStack Auto-Installer ${CLOUDSTACK_VERSION}
menu background splash.png

label auto
  menu label ^Install CloudStack (Automated)
  menu default
  kernel vmlinuz
  append initrd=initrd.img inst.ks=cdrom:/ks.cfg inst.stage2=hd:LABEL=CloudStack-Auto quiet inst.text inst.noninteractive

label manual
  menu label Install CloudStack (^Manual)
  kernel vmlinuz
  append initrd=initrd.img inst.stage2=hd:LABEL=CloudStack-Auto

label local
  menu label Boot from ^local drive
  localboot 0xffff
ISOLINUX

# Also update GRUB config for UEFI boot
if [ -f "${EXTRACT_DIR}/EFI/BOOT/grub.cfg" ]; then
    log "Configuring GRUB for UEFI boot..."
    cat > "${EXTRACT_DIR}/EFI/BOOT/grub.cfg" << GRUBCFG
set default="0"
set timeout=10

menuentry 'Install CloudStack (Automated)' --class fedora --class gnu-linux --class gnu --class os {
    linux /images/pxeboot/vmlinuz inst.ks=cdrom:/ks.cfg inst.stage2=hd:LABEL=CloudStack-Auto quiet inst.text inst.noninteractive
    initrd /images/pxeboot/initrd.img
}

menuentry 'Install CloudStack (Manual)' --class fedora --class gnu-linux --class gnu --class os {
    linux /images/pxeboot/vmlinuz inst.stage2=hd:LABEL=CloudStack-Auto
    initrd /images/pxeboot/initrd.img
}
GRUBCFG
fi

# Also update the embedded GRUB config inside efiboot.img if it exists.
# The EFI boot image contains its own grub.cfg that the firmware reads
# before the one on the ISO filesystem.
if [ -f "${EXTRACT_DIR}/images/efiboot.img" ]; then
    log "Updating embedded EFI boot image grub.cfg..."
    EFI_MNT="${WORK_DIR}/efi-mnt"
    mkdir -p "${EFI_MNT}"
    mount -o loop "${EXTRACT_DIR}/images/efiboot.img" "${EFI_MNT}" 2>/dev/null || true
    if mountpoint -q "${EFI_MNT}"; then
        if [ -f "${EFI_MNT}/EFI/BOOT/grub.cfg" ]; then
            cat > "${EFI_MNT}/EFI/BOOT/grub.cfg" << GRUBCFG
set default="0"
set timeout=10

menuentry 'Install CloudStack (Automated)' --class fedora --class gnu-linux --class gnu --class os {
    linux /images/pxeboot/vmlinuz inst.ks=cdrom:/ks.cfg inst.stage2=hd:LABEL=CloudStack-Auto quiet inst.text inst.noninteractive
    initrd /images/pxeboot/initrd.img
}

menuentry 'Install CloudStack (Manual)' --class fedora --class gnu-linux --class gnu --class os {
    linux /images/pxeboot/vmlinuz inst.stage2=hd:LABEL=CloudStack-Auto
    initrd /images/pxeboot/initrd.img
}
GRUBCFG
            log "  ✓ Updated grub.cfg inside efiboot.img"
        fi
        umount "${EFI_MNT}"
    fi
    rmdir "${EFI_MNT}" 2>/dev/null || true
fi

# Keep original .discinfo if it exists, otherwise create a simple one
if [ ! -f "${EXTRACT_DIR}/.discinfo" ]; then
    log "Creating .discinfo..."
    cat > "${EXTRACT_DIR}/.discinfo" << DISCINFO
$(date +%s)
Rocky Linux 9.7
x86_64
DISCINFO
fi

# Create the ISO
log "Creating ISO..."
cd "${EXTRACT_DIR}"

if ! command -v xorriso >/dev/null 2>&1; then
    error "xorriso not found. Install with: dnf install -y xorriso"
fi

log "Using xorriso for ISO creation..."
xorriso -as mkisofs \
    -o "../${OUTPUT_ISO}" \
    -b isolinux/isolinux.bin \
    -c isolinux/boot.cat \
    -no-emul-boot \
    -boot-load-size 4 \
    -boot-info-table \
    -J -R -V "CloudStack-Auto" \
    -joliet-long \
    -eltorito-alt-boot \
    -e images/efiboot.img \
    -no-emul-boot \
    -isohybrid-gpt-basdat \
    .

cd ..

# Make ISO hybrid (bootable from USB in both BIOS and UEFI modes)
log "Making ISO hybrid..."
if command -v isohybrid >/dev/null 2>&1; then
    isohybrid --uefi "${OUTPUT_ISO}" 2>/dev/null || \
        isohybrid "${OUTPUT_ISO}" 2>/dev/null || true
fi

# Calculate checksums
log "Calculating checksums..."
sha256sum "${OUTPUT_ISO}" > "${OUTPUT_ISO}.sha256"
md5sum "${OUTPUT_ISO}" > "${OUTPUT_ISO}.md5"

# Get ISO size
ISO_SIZE=$(du -h "${OUTPUT_ISO}" | cut -f1)

# Clean up
log "Cleaning up..."
mv "${WORK_DIR}/${OUTPUT_ISO}" "${BUILDER_DIR}/"
rm -rf "${WORK_DIR}"

log ""
log "=========================================="
log "CloudStack Auto-Installer ISO Build Complete!"
log "=========================================="
log ""
log "Output ISO: ${OUTPUT_ISO}"
log "Size: ${ISO_SIZE}"
log ""
log "Product: CloudStack ${CLOUDSTACK_VERSION}"
log ""
log "Features:"
log "  ✓ Automated installation (no prompts)"
log "  ✓ Installs to first disk (sda)"
log "  ✓ TUI auto-starts after installation"
log "  ✓ SSH enabled (root/cloudstack)"
log "  ✓ All tools pre-installed"
log ""
log "Usage:"
log "  1. Write to USB: dd if=${OUTPUT_ISO} of=/dev/sdX bs=4M status=progress"
log "  2. Boot from USB"
log "  3. Wait 10-15 minutes for installation"
log "  4. System reboots automatically"
log "  5. TUI starts automatically"
log ""
log "Installation is fully automated - no user interaction needed!"
log ""
log "Default credentials:"
log "  SSH: root / cloudstack"
log ""
