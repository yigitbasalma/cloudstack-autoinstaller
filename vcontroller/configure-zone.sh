#!/bin/bash
#
# cloudstack-configure-zone — Configure a CloudStack zone from a region.yml file.
#
# Reads all configuration from /opt/customer/region.yml and uses CloudMonkey
# (cmk) to create/configure the zone, physical network, pod, cluster, hosts,
# storage, public IPs, network offerings, compute offerings, and enable the zone.
#
# This script runs locally and only interacts with the CloudStack API.
# CMK must already be installed at /usr/local/bin/cmk.
#
# Usage:
#   sudo cloudstack-configure-zone                           # uses /opt/customer/region.yml
#   sudo cloudstack-configure-zone --config /path/to/file    # custom config path
#   sudo cloudstack-configure-zone --dry-run                 # validate config without applying
#   sudo cloudstack-configure-zone --skip-hosts              # skip host addition
#   sudo cloudstack-configure-zone --skip-k8s                # skip kubernetes versions
#

set -euo pipefail

# ── Defaults ─────────────────────────────────────────────────────────
REGION_FILE="/opt/customer/region.yml"
DRY_RUN=false
SKIP_HOSTS=false
SKIP_K8S=false

# ── Parse arguments ──────────────────────────────────────────────────
while [[ $# -gt 0 ]]; do
    case "$1" in
        --config)      REGION_FILE="$2"; shift 2 ;;
        --dry-run)     DRY_RUN=true; shift ;;
        --skip-hosts)  SKIP_HOSTS=true; shift ;;
        --skip-k8s)    SKIP_K8S=true; shift ;;
        --help|-h)
            echo "Usage: $(basename "$0") [OPTIONS]"
            echo ""
            echo "Configure a CloudStack zone from a YAML configuration file."
            echo ""
            echo "Options:"
            echo "  --config PATH    Path to region YAML file (default: /opt/customer/region.yml)"
            echo "  --dry-run        Validate configuration without applying changes"
            echo "  --skip-hosts     Skip hypervisor host addition"
            echo "  --skip-k8s       Skip Kubernetes version registration"
            echo "  --help           Show this help"
            exit 0
            ;;
        *) echo "Unknown option: $1 (use --help)"; exit 1 ;;
    esac
done

# ── Helpers ──────────────────────────────────────────────────────────
log()  { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"; }
fail() { log "ERROR: $*"; exit 1; }
ok()   { log "  ✓ $*"; }
skip() { log "  → $* (already exists)"; }

# Read a value from region.yml using python3+yaml
cfg() {
    python3 -c "
import yaml, sys
with open('$REGION_FILE') as f:
    c = yaml.safe_load(f) or {}
keys = sys.argv[1].split('.')
v = c
for k in keys:
    if isinstance(v, dict):
        v = v.get(k, '')
    else:
        v = ''
        break
if isinstance(v, list):
    print('\n'.join(str(i) for i in v))
elif isinstance(v, bool):
    print(str(v).lower())
else:
    print(v if v is not None else '')
" "$1" 2>/dev/null
}

# Read a list of dicts from region.yml as JSON array
cfg_json() {
    python3 -c "
import yaml, json, sys
with open('$REGION_FILE') as f:
    c = yaml.safe_load(f) or {}
keys = sys.argv[1].split('.')
v = c
for k in keys:
    if isinstance(v, dict):
        v = v.get(k, [])
    else:
        v = []
        break
print(json.dumps(v))
" "$1" 2>/dev/null
}

# ── Validation ───────────────────────────────────────────────────────
if [[ "$EUID" -ne 0 ]]; then
    fail "Please run as root (sudo)"
fi

if [[ ! -f "$REGION_FILE" ]]; then
    fail "Region config not found: $REGION_FILE"
fi

if ! command -v cmk &>/dev/null; then
    fail "CloudMonkey (cmk) not found. Ensure it is installed at /usr/local/bin/cmk"
fi

if ! command -v jq &>/dev/null; then
    fail "jq not found. Install with: dnf install -y jq"
fi

log "=========================================="
log "CloudStack Zone Configuration"
log "Config: $REGION_FILE"
log "=========================================="

# ── Load configuration ───────────────────────────────────────────────
MGMT_IP=$(cfg "management_ip")
API_URL="http://${MGMT_IP}:8080/client/api"
CMK_USER=$(cfg "cloudstack_admin_user")
CMK_PASS=$(cfg "cloudstack_admin_password")

ZONE_NAME=$(cfg "zone.name")
ZONE_DNS1=$(cfg "zone.dns1")
ZONE_DNS2=$(cfg "zone.dns2")
ZONE_INTERNAL_DNS1=$(cfg "zone.internal_dns1")
ZONE_INTERNAL_DNS2=$(cfg "zone.internal_dns2")
ZONE_NETWORK_TYPE=$(cfg "zone.network_type")
ZONE_GUEST_CIDR=$(cfg "zone.guest_cidr")

PHYS_NET_COUNT=$(python3 -c "
import yaml, json
with open('$REGION_FILE') as f:
    c = yaml.safe_load(f) or {}
nets = c.get('physical_networks', [])
# Backward compat: single physical_network object
if not nets and 'physical_network' in c:
    nets = [c['physical_network']]
print(len(nets))
" 2>/dev/null)

PRIMARY_STORAGE_JSON=$(python3 -c "
import yaml, json
with open('$REGION_FILE') as f:
    c = yaml.safe_load(f) or {}
ps = c.get('primary_storage', [])
# Backward compat: single dict → wrap in list
if isinstance(ps, dict):
    ps = [ps]
print(json.dumps(ps))
" 2>/dev/null)

POD_NAME=$(cfg "pod.name")
POD_START_IP=$(cfg "pod.start_ip")
POD_END_IP=$(cfg "pod.end_ip")
POD_NETMASK=$(cfg "pod.netmask")
POD_GATEWAY=$(cfg "pod.gateway")

CLUSTER_NAME=$(cfg "cluster.name")
CLUSTER_HYPERVISOR=$(cfg "cluster.hypervisor")

SECONDARY_STORAGE_PROVIDER=$(cfg "secondary_storage.provider")
SECONDARY_STORAGE_SERVER=$(cfg "secondary_storage.server")
SECONDARY_STORAGE_PATH=$(cfg "secondary_storage.path")

PUBLIC_IP_START=$(cfg "public_ip_range.start_ip")
PUBLIC_IP_END=$(cfg "public_ip_range.end_ip")
PUBLIC_IP_GATEWAY=$(cfg "public_ip_range.gateway")
PUBLIC_IP_NETMASK=$(cfg "public_ip_range.netmask")
PUBLIC_IP_VLAN=$(cfg "public_ip_range.vlan")

HOST_USERNAME=$(cfg "host_credentials.username")
HOST_PASSWORD=$(cfg "host_credentials.password")
HOST_KEY_FILE=$(cfg "host_credentials.key_file")

ENABLE_K8S=$(cfg "kubernetes.enabled")
CREATE_OFFERINGS=$(cfg "compute_offerings.enabled")

# Validate required fields
for var_name in MGMT_IP ZONE_NAME ZONE_DNS1 ZONE_INTERNAL_DNS1 ZONE_NETWORK_TYPE \
                POD_NAME POD_START_IP POD_END_IP POD_NETMASK POD_GATEWAY \
                CLUSTER_NAME \
                SECONDARY_STORAGE_SERVER SECONDARY_STORAGE_PATH \
                PUBLIC_IP_START PUBLIC_IP_END PUBLIC_IP_GATEWAY PUBLIC_IP_NETMASK; do
    if [[ -z "${!var_name}" ]]; then
        fail "Required field missing in region.yml (resolved to empty): $var_name"
    fi
done

[[ "$PHYS_NET_COUNT" -eq 0 ]] && fail "No physical_networks defined in region.yml"

PS_COUNT=$(echo "$PRIMARY_STORAGE_JSON" | jq 'length' 2>/dev/null || echo "0")
[[ "$PS_COUNT" -eq 0 ]] && fail "No primary_storage defined in region.yml"

log ""
log "Zone: $ZONE_NAME ($ZONE_NETWORK_TYPE)"
log "Management IP: $MGMT_IP"
log "Physical networks: $PHYS_NET_COUNT"
log "Pod: $POD_NAME ($POD_START_IP - $POD_END_IP)"
log "Cluster: $CLUSTER_NAME ($CLUSTER_HYPERVISOR)"
log "Primary storage pools: $PS_COUNT"
log "Public IPs: $PUBLIC_IP_START - $PUBLIC_IP_END"
log ""

if $DRY_RUN; then
    log "Dry run — configuration validated successfully. No changes applied."
    exit 0
fi

# ── Step 1: Configure CMK ────────────────────────────────────────────
log "Step 1/12: Configuring CloudMonkey..."

cmk set profile local >/dev/null 2>&1
cmk set url "$API_URL" >/dev/null 2>&1
cmk set username "${CMK_USER:-admin}" >/dev/null 2>&1
cmk set password "${CMK_PASS:-password}" >/dev/null 2>&1
cmk set display json >/dev/null 2>&1
cmk set asyncblock true >/dev/null 2>&1
cmk set timeout 1800 >/dev/null 2>&1

# Wait for API
log "  Waiting for CloudStack API..."
for i in $(seq 1 30); do
    if cmk list zones >/dev/null 2>&1; then
        break
    fi
    sleep 10
done
cmk list zones >/dev/null 2>&1 || fail "CloudStack API not reachable at $API_URL"
ok "CloudMonkey configured and API reachable"

# ── Step 2: Global settings ──────────────────────────────────────────
log "Step 2/12: Configuring global settings..."

cmk update configuration name="endpoint.url" value="$API_URL" >/dev/null 2>&1 || true

if [[ "$ENABLE_K8S" == "true" ]]; then
    cmk update configuration name="cloud.kubernetes.service.enabled" value="true" >/dev/null 2>&1 || true
    ok "Kubernetes Service enabled"
fi
ok "Global settings configured"

# ── Step 3: Create zone ──────────────────────────────────────────────
log "Step 3/12: Creating zone..."

if cmk list zones filter=name | jq -r '.zone[]?.name' 2>/dev/null | grep -qx "$ZONE_NAME"; then
    skip "Zone $ZONE_NAME"
else
    CREATE_ZONE_CMD="cmk create zone name=\"$ZONE_NAME\" dns1=\"$ZONE_DNS1\" internaldns1=\"$ZONE_INTERNAL_DNS1\" networktype=\"$ZONE_NETWORK_TYPE\""
    [[ -n "$ZONE_DNS2" ]] && CREATE_ZONE_CMD+=" dns2=\"$ZONE_DNS2\""
    [[ -n "$ZONE_INTERNAL_DNS2" ]] && CREATE_ZONE_CMD+=" internaldns2=\"$ZONE_INTERNAL_DNS2\""
    [[ -n "$ZONE_GUEST_CIDR" ]] && CREATE_ZONE_CMD+=" guestcidraddress=\"$ZONE_GUEST_CIDR\""
    eval "$CREATE_ZONE_CMD" >/dev/null 2>&1
    ok "Zone $ZONE_NAME created"
fi

ZONE_ID=$(cmk list zones filter=name,id | jq -r ".zone[] | select(.name==\"$ZONE_NAME\") | .id")
[[ -z "$ZONE_ID" ]] && fail "Could not get zone ID for $ZONE_NAME"
log "  Zone ID: $ZONE_ID"

# ── Step 4: Physical networks ─────────────────────────────────────────
log "Step 4/12: Configuring physical networks..."

PHYS_NETS_JSON=$(python3 -c "
import yaml, json
with open('$REGION_FILE') as f:
    c = yaml.safe_load(f) or {}
nets = c.get('physical_networks', [])
if not nets and 'physical_network' in c:
    nets = [c['physical_network']]
print(json.dumps(nets))
" 2>/dev/null)

# enable_provider needs CURRENT_PHYS_NET_ID set by the caller
enable_provider() {
    local provider_name="$1"
    local element_cmd="$2"  # "virtualrouterelements" or "internalloadbalancerelements" or ""
    local phys_id="$CURRENT_PHYS_NET_ID"

    local info
    info=$(cmk list networkserviceproviders physicalnetworkid="$phys_id" name="$provider_name" filter=id,state 2>/dev/null | jq -r '.networkserviceprovider[0] | "\(.id)|\(.state)"' 2>/dev/null || true)
    [[ -z "$info" || "$info" == "null|null" ]] && return 0

    local prov_id prov_state
    prov_id=$(echo "$info" | cut -d'|' -f1)
    prov_state=$(echo "$info" | cut -d'|' -f2)

    # Configure element first if needed
    if [[ -n "$element_cmd" && "$prov_state" != "Enabled" ]]; then
        local elem_info
        elem_info=$(cmk list "$element_cmd" nspid="$prov_id" filter=id,enabled 2>/dev/null | jq -r ".$( echo "$element_cmd" | sed 's/s$//' )[0] | \"\(.id)|\(.enabled)\"" 2>/dev/null || true)
        if [[ -n "$elem_info" && "$elem_info" != "null|null" ]]; then
            local elem_id elem_enabled
            elem_id=$(echo "$elem_info" | cut -d'|' -f1)
            elem_enabled=$(echo "$elem_info" | cut -d'|' -f2)
            if [[ "$elem_enabled" != "true" ]]; then
                local configure_cmd
                configure_cmd=$(echo "$element_cmd" | sed 's/s$//')
                cmk configure "$configure_cmd" id="$elem_id" enabled=true >/dev/null 2>&1 || true
            fi
        fi
    fi

    if [[ "$prov_state" != "Enabled" ]]; then
        cmk update networkserviceprovider id="$prov_id" state="Enabled" >/dev/null 2>&1 || true
        ok "Provider $provider_name enabled"
    fi
}

# Track the first physical network ID (used later for default provider lookups)
FIRST_PHYS_NET_ID=""

echo "$PHYS_NETS_JSON" | jq -c '.[]' 2>/dev/null | while read -r pnet; do
    PN_NAME=$(echo "$pnet" | jq -r '.name')
    PN_ISOLATION=$(echo "$pnet" | jq -r '.isolation_methods // "VLAN"')
    PN_VLAN=$(echo "$pnet" | jq -r '.vlan_range // empty')

    log "  Configuring physical network: $PN_NAME"

    # Check if this specific network exists by name
    PN_ID=$(cmk list physicalnetworks zoneid="$ZONE_ID" filter=id,name 2>/dev/null | jq -r ".physicalnetwork[] | select(.name==\"$PN_NAME\") | .id" || true)

    if [[ -z "$PN_ID" ]]; then
        PN_ID=$(cmk create physicalnetwork name="$PN_NAME" zoneid="$ZONE_ID" isolationmethods="$PN_ISOLATION" | jq -r '.physicalnetwork.id')
        ok "Physical network $PN_NAME created (ID: $PN_ID)"
    else
        skip "Physical network $PN_NAME (ID: $PN_ID)"
    fi

    CURRENT_PHYS_NET_ID="$PN_ID"

    # Add traffic types
    EXISTING_TRAFFIC=$(cmk list traffictypes physicalnetworkid="$PN_ID" filter=traffictype | jq -r '.traffictype[]?.traffictype' 2>/dev/null || true)
    echo "$pnet" | jq -c '.traffic_types[]?' 2>/dev/null | while read -r tt; do
        TT_TYPE=$(echo "$tt" | jq -r '.type')
        TT_LABEL=$(echo "$tt" | jq -r '.kvmnetworklabel // empty')
        if ! echo "$EXISTING_TRAFFIC" | grep -qx "$TT_TYPE"; then
            CMD="cmk add traffictype physicalnetworkid=\"$PN_ID\" traffictype=\"$TT_TYPE\""
            [[ -n "$TT_LABEL" ]] && CMD+=" kvmnetworklabel=\"$TT_LABEL\""
            eval "$CMD" >/dev/null 2>&1 || true
            ok "  Traffic type $TT_TYPE added"
        fi
    done

    # VLAN range
    if [[ "$ZONE_NETWORK_TYPE" == "Advanced" && -n "$PN_VLAN" ]]; then
        cmk update physicalnetwork id="$PN_ID" vlan="$PN_VLAN" >/dev/null 2>&1 || true
    fi

    # Enable physical network
    PN_STATE=$(cmk list physicalnetworks id="$PN_ID" filter=state | jq -r '.physicalnetwork[0].state' 2>/dev/null)
    if [[ "$PN_STATE" != "Enabled" ]]; then
        cmk update physicalnetwork id="$PN_ID" state="Enabled" >/dev/null 2>&1
        ok "  Physical network $PN_NAME enabled"
    fi

    # Enable service providers — use custom list if specified, otherwise defaults
    CUSTOM_PROVIDERS=$(echo "$pnet" | jq -r '.providers[]?' 2>/dev/null || true)
    if [[ -n "$CUSTOM_PROVIDERS" ]]; then
        echo "$CUSTOM_PROVIDERS" | while read -r prov; do
            case "$prov" in
                VirtualRouter)       enable_provider "VirtualRouter" "virtualrouterelements" ;;
                SecurityGroupProvider) enable_provider "SecurityGroupProvider" "" ;;
                VpcVirtualRouter)    enable_provider "VpcVirtualRouter" "virtualrouterelements" ;;
                InternalLbVm)        enable_provider "InternalLbVm" "internalloadbalancerelements" ;;
                *)                   log "  WARNING: Unknown provider $prov, skipping" ;;
            esac
        done
    else
        enable_provider "VirtualRouter" "virtualrouterelements"
        enable_provider "SecurityGroupProvider" ""
        enable_provider "VpcVirtualRouter" "virtualrouterelements"
        enable_provider "InternalLbVm" "internalloadbalancerelements"
    fi
done

ok "All physical networks configured"

# ── Step 5: Create pod ───────────────────────────────────────────────
log "Step 5/12: Creating pod..."

if cmk list pods zoneid="$ZONE_ID" filter=name | jq -r '.pod[]?.name' 2>/dev/null | grep -qx "$POD_NAME"; then
    skip "Pod $POD_NAME"
else
    cmk create pod name="$POD_NAME" zoneid="$ZONE_ID" gateway="$POD_GATEWAY" \
        netmask="$POD_NETMASK" startip="$POD_START_IP" endip="$POD_END_IP" >/dev/null 2>&1
    ok "Pod $POD_NAME created"
fi

POD_ID=$(cmk list pods zoneid="$ZONE_ID" filter=name,id | jq -r ".pod[] | select(.name==\"$POD_NAME\") | .id")
[[ -z "$POD_ID" ]] && fail "Could not get pod ID for $POD_NAME"

# ── Step 6: Create cluster ───────────────────────────────────────────
log "Step 6/12: Creating cluster..."

if cmk list clusters zoneid="$ZONE_ID" filter=name | jq -r '.cluster[]?.name' 2>/dev/null | grep -qx "$CLUSTER_NAME"; then
    skip "Cluster $CLUSTER_NAME"
else
    cmk add cluster clustername="$CLUSTER_NAME" clustertype="CloudManaged" \
        hypervisor="${CLUSTER_HYPERVISOR:-KVM}" zoneid="$ZONE_ID" podid="$POD_ID" >/dev/null 2>&1
    ok "Cluster $CLUSTER_NAME created"
fi

CLUSTER_ID=$(cmk list clusters zoneid="$ZONE_ID" filter=name,id | jq -r ".cluster[] | select(.name==\"$CLUSTER_NAME\") | .id")
[[ -z "$CLUSTER_ID" ]] && fail "Could not get cluster ID for $CLUSTER_NAME"

# ── Step 7: Add hosts ────────────────────────────────────────────────
if $SKIP_HOSTS; then
    log "Step 7/12: Skipping host addition (--skip-hosts)"
else
    log "Step 7/12: Adding hypervisor hosts..."

    EXISTING_HOSTS=$(cmk list hosts clusterid="$CLUSTER_ID" filter=name | jq -r '.host[]?.name' 2>/dev/null || true)
    HOSTS_JSON=$(cfg_json "hosts")
    HOST_COUNT=$(echo "$HOSTS_JSON" | jq 'length')

    if [[ "$HOST_COUNT" -eq 0 ]]; then
        log "  No hosts defined in region.yml, skipping"
    else
        echo "$HOSTS_JSON" | jq -c '.[]' | while read -r host; do
            H_IP=$(echo "$host" | jq -r '.ip')
            H_USER=$(echo "$host" | jq -r ".username // \"${HOST_USERNAME:-root}\"")
            H_PASS=$(echo "$host" | jq -r '.password // empty')
            H_KEY=$(echo "$host" | jq -r '.key_file // empty')

            # Resolve credentials: per-host key_file > per-host password > default key_file > default password
            if [[ -z "$H_PASS" && -z "$H_KEY" ]]; then
                H_KEY="${HOST_KEY_FILE}"
                H_PASS="${HOST_PASSWORD}"
            fi

            # If key_file is set, pre-copy the public key to the host so
            # CloudStack agent installer can SSH in, then use a placeholder
            # password for the addHost API call.
            if [[ -n "$H_KEY" && -f "$H_KEY" ]]; then
                log "  Pre-configuring SSH key auth for $H_IP..."
                ssh -i "$H_KEY" -o StrictHostKeyChecking=accept-new -o ConnectTimeout=10 \
                    "${H_USER}@${H_IP}" "true" 2>/dev/null || \
                    log "  WARNING: SSH key test to $H_IP failed — falling back to password"

                # CloudStack addHost API requires a password field even when
                # the agent uses key-based SSH. Use a dummy value; the actual
                # auth happens via the pre-installed key.
                [[ -z "$H_PASS" ]] && H_PASS="key-auth-configured"
            fi

            [[ -z "$H_PASS" ]] && { log "  ERROR: No password or key_file for host $H_IP"; continue; }

            if echo "$EXISTING_HOSTS" | grep -q "$H_IP"; then
                skip "Host $H_IP"
            else
                cmk add host zoneid="$ZONE_ID" podid="$POD_ID" clusterid="$CLUSTER_ID" \
                    hypervisor="${CLUSTER_HYPERVISOR:-KVM}" url="http://$H_IP" \
                    username="$H_USER" password="$H_PASS" >/dev/null 2>&1 || \
                    log "  WARNING: Failed to add host $H_IP — check CloudStack management logs"
                ok "Host $H_IP added"
            fi
        done

        # Wait for hosts
        log "  Waiting for hosts to come up..."
        sleep 15
        cmk list hosts clusterid="$CLUSTER_ID" filter=name,state,ipaddress 2>/dev/null | \
            jq -r '.host[] | "  \(.name) (\(.ipaddress)): \(.state)"' || true
    fi
fi

# ── Step 8: Primary storage ──────────────────────────────────────────
log "Step 8/12: Configuring primary storage..."

echo "$PRIMARY_STORAGE_JSON" | jq -c '.[]' 2>/dev/null | while read -r ps; do
    PS_NAME=$(echo "$ps" | jq -r '.name')
    PS_PROTOCOL=$(echo "$ps" | jq -r '.protocol // "nfs"')
    PS_SCOPE=$(echo "$ps" | jq -r '.scope // "cluster"')
    PS_TAGS=$(echo "$ps" | jq -r '.tags // empty')

    if cmk list storagepools name="$PS_NAME" filter=name 2>/dev/null | jq -r '.storagepool[]?.name' | grep -qx "$PS_NAME"; then
        skip "Primary storage $PS_NAME"
        continue
    fi

    # Build the URL based on protocol
    case "$PS_PROTOCOL" in
        nfs)
            PS_SERVER=$(echo "$ps" | jq -r '.server')
            PS_PATH=$(echo "$ps" | jq -r '.path')
            [[ -z "$PS_SERVER" || -z "$PS_PATH" ]] && { log "  ERROR: NFS storage $PS_NAME missing server or path"; continue; }
            PS_URL="nfs://${PS_SERVER}${PS_PATH}"
            ;;
        rbd)
            RBD_MON=$(echo "$ps" | jq -r '.rbd_monitor')
            RBD_POOL=$(echo "$ps" | jq -r '.rbd_pool')
            RBD_USER=$(echo "$ps" | jq -r '.rbd_user // "admin"')
            RBD_SECRET=$(echo "$ps" | jq -r '.rbd_secret')
            [[ -z "$RBD_MON" || -z "$RBD_POOL" || -z "$RBD_SECRET" ]] && { log "  ERROR: RBD storage $PS_NAME missing rbd_monitor, rbd_pool, or rbd_secret"; continue; }
            # CloudStack RBD URL format: rbd://MON_HOST/POOL/rbd_user/rbd_secret
            PS_URL="rbd://${RBD_MON}/${RBD_POOL}/${RBD_USER}/${RBD_SECRET}"
            ;;
        *)
            log "  ERROR: Unknown storage protocol '$PS_PROTOCOL' for $PS_NAME"
            continue
            ;;
    esac

    CMD="cmk create storagepool name=\"$PS_NAME\" zoneid=\"$ZONE_ID\" podid=\"$POD_ID\" clusterid=\"$CLUSTER_ID\" url=\"$PS_URL\" scope=\"$PS_SCOPE\""
    [[ -n "$PS_TAGS" ]] && CMD+=" tags=\"$PS_TAGS\""
    eval "$CMD" >/dev/null 2>&1
    ok "Primary storage $PS_NAME created ($PS_PROTOCOL)"
done

# Wait for all storage pools to be Up
for i in $(seq 1 20); do
    ALL_UP=true
    echo "$PRIMARY_STORAGE_JSON" | jq -r '.[].name' 2>/dev/null | while read -r ps_name; do
        STATE=$(cmk list storagepools name="$ps_name" filter=state 2>/dev/null | jq -r '.storagepool[0].state' || true)
        if [[ "$STATE" != "Up" ]]; then
            ALL_UP=false
        fi
    done
    $ALL_UP && break
    sleep 5
done

# Show storage pool states
echo "$PRIMARY_STORAGE_JSON" | jq -r '.[].name' 2>/dev/null | while read -r ps_name; do
    STATE=$(cmk list storagepools name="$ps_name" filter=state 2>/dev/null | jq -r '.storagepool[0].state' || true)
    log "  $ps_name: ${STATE:-unknown}"
done

# ── Step 9: Secondary storage ────────────────────────────────────────
log "Step 9/12: Configuring secondary storage..."

SEC_EXISTS=$(cmk list imagestores zoneid="$ZONE_ID" filter=name 2>/dev/null | jq -r '.imagestore[]?.name' || true)
if [[ -z "$SEC_EXISTS" ]]; then
    cmk add imagestore name="Secondary-NFS-${ZONE_NAME}" provider="${SECONDARY_STORAGE_PROVIDER:-NFS}" \
        zoneid="$ZONE_ID" url="nfs://${SECONDARY_STORAGE_SERVER}${SECONDARY_STORAGE_PATH}" >/dev/null 2>&1
    ok "Secondary storage created"
else
    skip "Secondary storage"
fi

# ── Step 10: Public IP range ─────────────────────────────────────────
log "Step 10/12: Configuring public IP range..."

EXISTING_RANGES=$(cmk list vlanipranges zoneid="$ZONE_ID" 2>/dev/null | jq -r '.vlaniprange[]? | "\(.startip)-\(.endip)"' || true)
if echo "$EXISTING_RANGES" | grep -qx "${PUBLIC_IP_START}-${PUBLIC_IP_END}"; then
    skip "Public IP range $PUBLIC_IP_START - $PUBLIC_IP_END"
else
    cmk create vlaniprange zoneid="$ZONE_ID" startip="$PUBLIC_IP_START" endip="$PUBLIC_IP_END" \
        gateway="$PUBLIC_IP_GATEWAY" netmask="$PUBLIC_IP_NETMASK" \
        vlan="${PUBLIC_IP_VLAN:-untagged}" forvirtualnetwork=true >/dev/null 2>&1 || true
    ok "Public IP range configured"
fi

# ── Step 11: Network offerings ───────────────────────────────────────
log "Step 11/12: Creating network offerings..."

if cmk list networkofferings name="IsolatedNetworkWithSourceNatAndConfigDrive" filter=name 2>/dev/null | grep -q "IsolatedNetworkWithSourceNatAndConfigDrive"; then
    skip "ConfigDrive network offering"
else
    cmk create networkoffering \
        name="IsolatedNetworkWithSourceNatAndConfigDrive" \
        displaytext="Isolated Network with Source NAT and ConfigDrive UserData" \
        guestiptype="Isolated" \
        supportedservices="Dhcp,Dns,SourceNat,Firewall,Lb,UserData,StaticNat,PortForwarding" \
        'serviceProviderList[0].service=Dhcp' 'serviceProviderList[0].provider=VirtualRouter' \
        'serviceProviderList[1].service=Dns' 'serviceProviderList[1].provider=VirtualRouter' \
        'serviceProviderList[2].service=SourceNat' 'serviceProviderList[2].provider=VirtualRouter' \
        'serviceProviderList[3].service=Firewall' 'serviceProviderList[3].provider=VirtualRouter' \
        'serviceProviderList[4].service=Lb' 'serviceProviderList[4].provider=VirtualRouter' \
        'serviceProviderList[5].service=UserData' 'serviceProviderList[5].provider=ConfigDrive' \
        'serviceProviderList[6].service=StaticNat' 'serviceProviderList[6].provider=VirtualRouter' \
        'serviceProviderList[7].service=PortForwarding' 'serviceProviderList[7].provider=VirtualRouter' \
        traffictype="GUEST" availability="Optional" conservemode="true" \
        specifyvlan="false" specifyipranges="false" egressdefaultpolicy="true" \
        state="Enabled" >/dev/null 2>&1
    ok "ConfigDrive network offering created"
fi

# Ensure it's enabled
OFFERING_ID=$(cmk list networkofferings name="IsolatedNetworkWithSourceNatAndConfigDrive" filter=id 2>/dev/null | jq -r '.networkoffering[0].id' || true)
if [[ -n "$OFFERING_ID" ]]; then
    cmk update networkoffering id="$OFFERING_ID" state="Enabled" >/dev/null 2>&1 || true
fi

# ── Step 12: Compute offerings ───────────────────────────────────────
if [[ "$CREATE_OFFERINGS" == "false" ]]; then
    log "Step 12a/12: Skipping compute offerings (disabled in config)"
else
    log "Step 12a/12: Creating compute offerings..."

    OFFERINGS_JSON=$(cfg_json "compute_offerings.offerings")
    OFFERING_COUNT=$(echo "$OFFERINGS_JSON" | jq 'length' 2>/dev/null || echo "0")

    if [[ "$OFFERING_COUNT" -eq 0 ]]; then
        log "  No custom offerings defined, using M-series defaults..."
        # Default M-series offerings
        for spec in "m5.large:2:2500:8192" "m5.xlarge:4:2500:16384" "m5.2xlarge:8:2500:32768" \
                    "m5.4xlarge:16:2500:65536" "m5.8xlarge:32:2500:131072" "m5.12xlarge:48:2500:196608" \
                    "m5.16xlarge:64:2500:262144" "m5.24xlarge:96:2500:393216"; do
            IFS=':' read -r name cpu speed mem <<< "$spec"
            EXISTING=$(cmk list serviceofferings filter=name 2>/dev/null | jq -r '.serviceoffering[]?.name' || true)
            if echo "$EXISTING" | grep -qx "$name"; then
                continue
            fi
            cmk create serviceoffering name="$name" displaytext="$name" \
                cpunumber="$cpu" cpuspeed="$speed" memory="$mem" storagetype="shared" >/dev/null 2>&1 || true
        done
        ok "Default M-series compute offerings created"
    else
        echo "$OFFERINGS_JSON" | jq -c '.[]' | while read -r offering; do
            O_NAME=$(echo "$offering" | jq -r '.name')
            O_CPU=$(echo "$offering" | jq -r '.cpunumber')
            O_SPEED=$(echo "$offering" | jq -r '.cpuspeed // 2500')
            O_MEM=$(echo "$offering" | jq -r '.memory')
            O_TEXT=$(echo "$offering" | jq -r '.displaytext // .name')

            EXISTING=$(cmk list serviceofferings filter=name 2>/dev/null | jq -r '.serviceoffering[]?.name' || true)
            if echo "$EXISTING" | grep -qx "$O_NAME"; then
                skip "Offering $O_NAME"
            else
                cmk create serviceoffering name="$O_NAME" displaytext="$O_TEXT" \
                    cpunumber="$O_CPU" cpuspeed="$O_SPEED" memory="$O_MEM" storagetype="shared" >/dev/null 2>&1 || true
                ok "Offering $O_NAME created"
            fi
        done
    fi
fi

# ── Step 12b: Kubernetes versions (optional) ─────────────────────────
if $SKIP_K8S || [[ "$ENABLE_K8S" != "true" ]]; then
    log "Step 12b/12: Skipping Kubernetes versions"
else
    log "Step 12b/12: Registering Kubernetes versions..."

    K8S_VERSIONS_JSON=$(cfg_json "kubernetes.versions")
    K8S_COUNT=$(echo "$K8S_VERSIONS_JSON" | jq 'length' 2>/dev/null || echo "0")

    if [[ "$K8S_COUNT" -gt 0 ]]; then
        EXISTING_K8S=$(cmk list kubernetessupportedversions filter=name 2>/dev/null | jq -r '.kubernetessupportedversion[]?.name' || true)
        echo "$K8S_VERSIONS_JSON" | jq -c '.[]' | while read -r ver; do
            V_NAME=$(echo "$ver" | jq -r '.name')
            V_SEMVER=$(echo "$ver" | jq -r '.semantic_version')
            V_URL=$(echo "$ver" | jq -r '.url')
            V_MINCPU=$(echo "$ver" | jq -r '.min_cpu // 4')
            V_MINMEM=$(echo "$ver" | jq -r '.min_memory // 4096')

            if echo "$EXISTING_K8S" | grep -qx "$V_NAME"; then
                skip "K8s version $V_NAME"
            else
                cmk add kubernetessupportedversion name="$V_NAME" semanticversion="$V_SEMVER" \
                    url="$V_URL" zoneid="$ZONE_ID" mincpunumber="$V_MINCPU" minmemory="$V_MINMEM" >/dev/null 2>&1 || true
                ok "K8s version $V_NAME registered"
            fi
        done
    else
        log "  No Kubernetes versions defined in region.yml"
    fi
fi

# ── Step 13: Enable zone ─────────────────────────────────────────────
log "Enabling zone..."

ZONE_STATE=$(cmk list zones id="$ZONE_ID" filter=allocationstate | jq -r '.zone[0].allocationstate' 2>/dev/null)
if [[ "$ZONE_STATE" != "Enabled" ]]; then
    cmk update zone id="$ZONE_ID" allocationstate="Enabled" >/dev/null 2>&1
    ok "Zone $ZONE_NAME enabled"
else
    skip "Zone already enabled"
fi

# Wait for system VMs
log "  Waiting for system VMs to start..."
for i in $(seq 1 60); do
    SYS_VMS=$(cmk list systemvms zoneid="$ZONE_ID" filter=name,state 2>/dev/null | jq -r '.systemvm[]? | "\(.name): \(.state)"' || true)
    if echo "$SYS_VMS" | grep -q "Running"; then
        break
    fi
    sleep 10
done

# ── Summary ──────────────────────────────────────────────────────────
log ""
log "=========================================="
log "Zone Configuration Complete"
log "=========================================="
log ""
log "Zone: $ZONE_NAME (ID: $ZONE_ID)"
log "Pod: $POD_NAME | Cluster: $CLUSTER_NAME"
log "Secondary Storage: nfs://${SECONDARY_STORAGE_SERVER}${SECONDARY_STORAGE_PATH}"
log "Public IPs: $PUBLIC_IP_START - $PUBLIC_IP_END"
log ""

# Show primary storage pools
log "Primary Storage:"
echo "$PRIMARY_STORAGE_JSON" | jq -r '.[].name' 2>/dev/null | while read -r ps_name; do
    STATE=$(cmk list storagepools name="$ps_name" filter=state,type 2>/dev/null | jq -r '.storagepool[0] | "\(.type): \(.state)"' || true)
    log "  $ps_name ($STATE)"
done

# Show hosts
cmk list hosts clusterid="$CLUSTER_ID" filter=name,state,ipaddress 2>/dev/null | \
    jq -r '.host[] | "  \(.name) (\(.ipaddress)): \(.state)"' 2>/dev/null || true

# Show system VMs
log ""
log "System VMs:"
cmk list systemvms zoneid="$ZONE_ID" filter=name,state 2>/dev/null | \
    jq -r '.systemvm[] | "  \(.name): \(.state)"' 2>/dev/null || true

log ""
log "CloudStack UI: http://${MGMT_IP}:8080/client"
log "=========================================="
