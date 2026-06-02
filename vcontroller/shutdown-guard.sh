#!/bin/bash
#
# CloudStack shutdown/reboot guard.
#
# Wrapper scripts placed in /usr/local/sbin/ that intercept the
# standard shutdown and reboot commands.  They warn the operator
# to use the graceful-shutdown script instead, which handles VM
# migration and Ceph flag management before powering off.
#
# Pass --force (or -f) to bypass the guard and run the real command.
#
# Installation (run as root):
#   bash /usr/sbin/cloudstack-shutdown-guard install
#
# Removal:
#   bash /usr/sbin/cloudstack-shutdown-guard uninstall
#

set -euo pipefail

GUARD_DIR="/usr/local/sbin"
GRACEFUL_SCRIPT="/usr/sbin/cloudstack-graceful-shutdown"

install_guards() {
    # --- shutdown guard ---
    cat > "${GUARD_DIR}/shutdown" <<'GUARD'
#!/bin/bash
for arg in "$@"; do
    if [[ "$arg" == "--force" || "$arg" == "-f" ]]; then
        exec /usr/sbin/shutdown "${@/--force/}" 
    fi
done
echo ""
echo "╔══════════════════════════════════════════════════════════════╗"
echo "║  WARNING: Direct shutdown is disabled on CloudStack nodes.     ║"
echo "║                                                             ║"
echo "║  Use the graceful shutdown script instead:                  ║"
echo "║    sudo cloudstack-graceful-shutdown            (shutdown)     ║"
echo "║    sudo cloudstack-graceful-shutdown --reboot   (reboot)       ║"
echo "║                                                             ║"
echo "║  This ensures VMs are migrated and Ceph is handled safely.  ║"
echo "║                                                             ║"
echo "║  To force shutdown anyway:                                  ║"
echo "║    sudo shutdown --force [options]                          ║"
echo "╚══════════════════════════════════════════════════════════════╝"
echo ""
exit 1
GUARD
    chmod +x "${GUARD_DIR}/shutdown"

    # --- reboot guard ---
    cat > "${GUARD_DIR}/reboot" <<'GUARD'
#!/bin/bash
for arg in "$@"; do
    if [[ "$arg" == "--force" || "$arg" == "-f" ]]; then
        exec /usr/sbin/reboot "${@/--force/}"
    fi
done
echo ""
echo "╔══════════════════════════════════════════════════════════════╗"
echo "║  WARNING: Direct reboot is disabled on CloudStack nodes.       ║"
echo "║                                                             ║"
echo "║  Use the graceful shutdown script instead:                  ║"
echo "║    sudo cloudstack-graceful-shutdown --reboot                  ║"
echo "║                                                             ║"
echo "║  This ensures VMs are migrated and Ceph is handled safely.  ║"
echo "║                                                             ║"
echo "║  To force reboot anyway:                                    ║"
echo "║    sudo reboot --force                                      ║"
echo "╚══════════════════════════════════════════════════════════════╝"
echo ""
exit 1
GUARD
    chmod +x "${GUARD_DIR}/reboot"

    # --- poweroff guard (alias for shutdown) ---
    cat > "${GUARD_DIR}/poweroff" <<'GUARD'
#!/bin/bash
for arg in "$@"; do
    if [[ "$arg" == "--force" || "$arg" == "-f" ]]; then
        exec /usr/sbin/poweroff "${@/--force/}"
    fi
done
echo ""
echo "╔══════════════════════════════════════════════════════════════╗"
echo "║  WARNING: Direct poweroff is disabled on CloudStack nodes.     ║"
echo "║                                                             ║"
echo "║  Use the graceful shutdown script instead:                  ║"
echo "║    sudo cloudstack-graceful-shutdown                           ║"
echo "║                                                             ║"
echo "║  This ensures VMs are migrated and Ceph is handled safely.  ║"
echo "║                                                             ║"
echo "║  To force poweroff anyway:                                  ║"
echo "║    sudo poweroff --force                                    ║"
echo "╚══════════════════════════════════════════════════════════════╝"
echo ""
exit 1
GUARD
    chmod +x "${GUARD_DIR}/poweroff"

    echo "CloudStack shutdown guards installed in ${GUARD_DIR}/"
    echo "  ${GUARD_DIR}/shutdown"
    echo "  ${GUARD_DIR}/reboot"
    echo "  ${GUARD_DIR}/poweroff"
}

uninstall_guards() {
    rm -f "${GUARD_DIR}/shutdown" "${GUARD_DIR}/reboot" "${GUARD_DIR}/poweroff"
    echo "CloudStack shutdown guards removed."
}

case "${1:-}" in
    install)   install_guards ;;
    uninstall) uninstall_guards ;;
    *)
        echo "Usage: $0 {install|uninstall}"
        exit 1
        ;;
esac
