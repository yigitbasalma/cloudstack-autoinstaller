# CloudStack Automated Installer

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![OS: Rocky Linux 9](https://img.shields.io/badge/OS-Rocky%20Linux%209-10B981.svg)](https://rockylinux.org/)
[![CloudStack: 4.x](https://img.shields.io/badge/CloudStack-4.x-orange.svg)](https://cloudstack.apache.org/)
[![Tests: Hypothesis](https://img.shields.io/badge/Tests-Hypothesis-purple.svg)](https://hypothesis.readthedocs.io/)

Complete automated installation suite for CloudStack cloud infrastructure on Rocky Linux 9. Deploys a fully configured cloud platform from bare metal — management servers, hypervisors, storage, networking, and HA clustering — with a single boot from USB.

## Architecture

```
┌──────────────────────────────────────────────────────────────────┐
│                        TUI Wizard                                │
│  Collects config → /etc/cloudstack/config.yaml                   │
│  Storage: Ceph / Local / NFS  │  Mode: Standalone / HA          │
└──────────────────────────────────────────────────────────────────┘
                               ↓
┌──────────────────────────────────────────────────────────────────┐
│                     VController Service                          │
│  Watches config → Orchestrates full provisioning pipeline       │
│                                                                  │
│  ┌─────────┐  ┌──────────┐  ┌──────────┐  ┌─────────────────┐  │
│  │ Network  │→ │  Ceph    │→ │Hypervisor│→ │ VM Provisioning │  │
│  │  Setup   │  │  Deploy  │  │  Agent   │  │ + Ansible Config│  │
│  └─────────┘  └──────────┘  └──────────┘  └─────────────────┘  │
└──────────────────────────────────────────────────────────────────┘
                               ↓
┌──────────────────────────────────────────────────────────────────┐
│                   CloudStack Infrastructure                      │
│                                                                  │
│  ┌────────────┐  ┌───────────┐  ┌──────────┐  ┌─────────────┐  │
│  │ Management │  │   MySQL   │  │   Ceph   │  │  Hypervisor  │  │
│  │  Server VM │  │ Server VM │  │ Storage  │  │    Agent     │  │
│  └────────────┘  └───────────┘  └──────────┘  └─────────────┘  │
│                                                                  │
│  Primary: RBD (Ceph block)  │  Secondary: CephFS via NFS gateway│
└──────────────────────────────────────────────────────────────────┘
```

For a deeper dive into component interactions and internal flows, see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Quick Start

### Auto-Installer ISO (Recommended)

#### Prerequisites

The build script runs on **Rocky Linux 9 / RHEL 9** and requires the following tools. Install them before running `make build`:

```bash
# Enable CRB repository (required for some build deps)
sudo dnf config-manager --set-enabled crb

# Install all build dependencies
sudo dnf install -y \
    xorriso \
    curl \
    createrepo_c \
    dnf-plugins-core \
    yum-utils \
    rsync \
    python3-pip \
    pkgconf-pkg-config \
    ansible-core
```

> **Note:** The build process downloads Rocky Linux ISO (~1.5 GB), all required RPMs, Python wheels, Ansible collections, and the SystemVM template (~2 GB) at build time. A reliable internet connection and ~15 GB of free disk space are required.

#### Build and Flash

```bash
cd iso-builder
sudo make build
sudo dd if=cloudstack-*.iso of=/dev/sdX bs=4M status=progress
```

#### Build Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `CLOUDSTACK_VERSION` | `4.22.1.0` | CloudStack RPM version to embed in the ISO |
| `CLOUDSTACK_REPO_URL` | `http://download.cloudstack.org/centos/9/<major.minor>/` | RPM repository URL for CloudStack packages |

Examples:

```bash
# Build with a specific version
sudo CLOUDSTACK_VERSION=4.19.1.0 make build

# Build from a custom internal repository
sudo CLOUDSTACK_VERSION=4.20.0.0 \
     CLOUDSTACK_REPO_URL=https://repo.example.com/cloudstack/4.20/rpm/ \
     make build

# Build from the official Apache CloudStack repository
sudo CLOUDSTACK_VERSION=4.19.1.0 \
     CLOUDSTACK_REPO_URL=http://download.cloudstack.org/centos/9/4.19/ \
     make build
```

#### Supported CloudStack Versions

| CloudStack | Status |
|------------|--------|
| 4.22.x | Supported (default) |
| 4.20.x | Supported |
| 4.19.x | Supported |
| < 4.19 | Untested |

#### Boot and Install

Boot from USB. Installation takes ~15 minutes. System reboots automatically and the TUI wizard appears on the console.

> **⚠️ Security Warning:** The default root password is `cloudstack`. Change it immediately after first login — especially in any non-isolated environment.
>
> ```bash
> passwd root
> ```

SSH access after install: `ssh root@<ip>`

### Manual Installation

```bash
# Install TUI
cd tui && pip3 install -r requirements.txt && python3 main.py

# Install VController
cd vcontroller && sudo ./install.sh && sudo systemctl start vcontroller
```

## Storage Backends

The TUI wizard presents three storage options during cluster creation:

### Ceph (Default — Distributed Storage)

Primary storage uses Ceph RBD (block devices). Secondary storage uses CephFS exported through a Ceph NFS gateway (NFS-Ganesha), so the management VM only needs `nfs-utils` — no Ceph client packages.

```
Hypervisor Host                    Management VM
┌──────────────────────┐          ┌──────────────────┐
│  Ceph Cluster        │          │                  │
│  ├─ RBD pool ────────│──────────│→ Primary (RBD)   │
│  ├─ CephFS           │          │                  │
│  │   └─ NFS Gateway ─│──NFS────│→ /mnt/secondary  │
│  └─ OSD disks        │          │  (nfs-utils only)│
└──────────────────────┘          └──────────────────┘
```

Provisioning flow:
1. `cephadm bootstrap` creates the cluster
2. OSD disks added, RBD pool (`cloudstack-primary`) created
3. CephFS filesystem (`cloudstack-secondary`) created with MDS
4. NFS gateway (`cloudstack-nfs`) deployed via cephadm
5. CephFS exported as `/export/secondary` over NFS
6. Management VM mounts `ceph_mon_ip:/export/secondary` as NFS

### Local (Single Node)

No shared storage. Secondary storage is a local directory. Suitable for testing or single-node deployments. VM migration between nodes is not supported with this backend.

### NFS (External NFS Server)

Uses an external NFS server for both primary and secondary storage. The operator provides the NFS server IP and share paths during setup.

```yaml
# Config when NFS is selected
storage_backend: nfs
nfs_server_ip: 192.168.1.200
nfs_primary_path: /export/primary
nfs_secondary_path: /export/secondary
nfs_system_reserved_path: /export/system_reserved
```

Both `/mnt/primary` and `/mnt/secondary` are mounted from the configured NFS paths (defaults: `/export/primary` and `/export/secondary`). The `system_reserved` share is used for CloudStack VM disks.

## Deployment Modes

### Standalone
- 1 management server VM
- 1 MySQL server VM
- N hypervisor nodes

### HA (High Availability)
- 3 management server VMs
- 3 MySQL server VMs (with replication)
- HAProxy + Keepalived for VIP
- N hypervisor nodes

## Cluster Management

### Coordinator and Follower Nodes

Every cluster has one **coordinator** node and zero or more **follower** nodes. The coordinator is the first node you set up (the one where you select "Create New Cluster" in the TUI). It runs the heartbeat server and the cluster API. Followers are additional hypervisor nodes that join the cluster and connect back to the coordinator.

#### Automatic Coordinator Election

If the coordinator becomes unreachable, the remaining nodes automatically elect a new one — no manual intervention required. The process:

1. HeartbeatClient detects coordinator loss (timeout: 15s)
2. All follower nodes broadcast a UDP election message on port 5555 (`cluster_name:election:<ip>`) every 2 seconds
3. Each node collects candidate IPs from peers for 30 seconds
4. The node with the **lowest IP address** (numeric, octet-by-octet) wins
5. The winner transitions to coordinator: updates `config.yaml` (`is_master: true`), stops its HeartbeatClient, starts a HeartbeatServer
6. Losers reconnect their HeartbeatClient to the new coordinator's IP

If the original coordinator comes back before the 30-second election period ends, the election is cancelled and all nodes resume following the original coordinator.

The `cloudstack-failover-coordinator` script is available for cases where you need to force a manual promotion outside of this process.

### Node Discovery

Nodes communicate via TCP heartbeat on port 4321. The coordinator runs a heartbeat server; followers connect as clients.

- Heartbeat interval: 5 seconds (configurable via `HEARTBEAT_INTERVAL` env var)
- Follower timeout: 30 seconds (configurable via `HEARTBEAT_FOLLOWER_TIMEOUT` env var)
- Coordinator timeout: 15 seconds (configurable via `HEARTBEAT_COORDINATOR_TIMEOUT` env var)
- VMs automatically recovered when missing (health monitor runs every 60s)

### Adding Nodes

1. Boot new server from ISO
2. Select "Join Existing Cluster" in TUI
3. Enter coordinator IP
4. Topology fetched automatically (storage backend, network config, DNS)
5. Node joins, VMs rebalanced

### Admin Commands

After installation, the following `cloudstack-*` commands are available system-wide under `/usr/sbin/`:

| Command | Description |
|---------|-------------|
| `cloudstack-vm-distribution` | Show VM placement across all nodes |
| `cloudstack-destroy-vms` | Tear down all VMs on the current node |
| `cloudstack-graceful-shutdown` | Ordered cluster shutdown (migrates VMs first) |
| `cloudstack-migrate-infra-vms` | Migrate infrastructure VMs to another node |
| `cloudstack-failover-coordinator` | Manually promote a follower to coordinator |
| `cloudstack-configure-zone` | Configure CloudStack zone via CloudMonkey |
| `cloudstack-shutdown-guard` | Warns operators to use graceful-shutdown instead of raw shutdown/reboot |

```bash
# Examples
sudo cloudstack-vm-distribution
sudo cloudstack-graceful-shutdown
sudo cloudstack-failover-coordinator
```

> **Note:** Always use `cloudstack-graceful-shutdown` instead of `shutdown` or `reboot` directly. The shutdown guard will warn you if you try to bypass this.

### Monitoring

```bash
# VM distribution across nodes
sudo cloudstack-vm-distribution

# VController logs
journalctl -u vcontroller -f
```

### Uninstall

```bash
# Uninstall VController service
cd vcontroller && sudo ./uninstall.sh
```

## Configuration

### Config File: `/etc/cloudstack/config.yaml`

```yaml
mode: create              # create | join
cluster_name: production
is_master: true

# Network
host_ip: 192.168.1.5
host_prefix: 24
host_gw: 192.168.1.1
primary_dns: 8.8.8.8
secondary_dns: 8.8.4.4
mgmt_interfaces: [eno1]
mgmt_bond: false

# Storage
storage_backend: ceph     # ceph | local | nfs
nfs_server_ip: ""         # only when storage_backend == nfs
storage_separate: false
ceph_osd_disks: [sdb, sdc]
ceph_public_network: 192.168.1.0/24

# VMs
mgmt_ip: 192.168.1.10
db_mode: auto
mysql_ip: 192.168.1.11

# HA (optional)
ha_mode: false
ha_mgmt_ips: []
ha_mysql_ips: []
ha_vip: ""
```

### State File: `/etc/cloudstack/state.yaml`

Tracks provisioning progress. Reset individual flags to re-trigger steps:

```bash
# Re-trigger Ceph deployment
python3 -c "
import yaml
with open('/etc/cloudstack/state.yaml') as f: state = yaml.safe_load(f) or {}
state['ceph_deployed'] = False
with open('/etc/cloudstack/state.yaml', 'w') as f: yaml.dump(state, f)
"
sudo touch /etc/cloudstack/config.yaml  # triggers VController
```

Note: this only works when mode is `create`. If the node is already `active`, run the playbook directly:

```bash
sudo ansible-playbook /opt/cloudstack/vcontroller/playbooks/ceph-storage.yml \
  -e "ceph_public_network=..." -e "ceph_mon_ip=..." -e "ceph_osd_disks=[...]"
```

## Project Structure

```
cloudstack-installer/
├── tui/                                    # Terminal UI installer
│   ├── main.py                             # Entry point
│   ├── requirements.txt
│   └── src/
│       ├── wizard.py                       # Setup wizard (create + join flows)
│       ├── validation.py                   # IP, CIDR, storage config validation
│       ├── cluster_config.py               # Topology fetch from coordinator
│       ├── dashboard.py                    # Live system monitoring dashboard
│       ├── ha_collector.py                 # HA status collection
│       ├── ui_components.py                # Curses UI primitives
│       ├── views.py                        # Dashboard views
│       ├── config.py                       # Config file I/O
│       ├── log_viewer.py                   # Log viewer
│       └── utils.py                        # Network/disk utilities
│
├── vcontroller/                            # Orchestrator service
│   ├── main.py                             # VController class + main loop
│   ├── vcontroller.service                 # Systemd unit
│   ├── install.sh / uninstall.sh
│   ├── requirements.txt
│   ├── cluster-status.py                   # Cluster monitoring CLI
│   ├── vm-distribution.sh                  # Show VM distribution across nodes
│   ├── expand-ceph.sh                      # Add OSDs to existing cluster
│   ├── destroy-vms.sh                      # Tear down all VMs
│   ├── graceful-shutdown.sh                # Ordered cluster shutdown
│   ├── migrate-infra-vms.sh                # Migrate infrastructure VMs between nodes
│   ├── failover-coordinator.sh             # Manual coordinator failover
│   │
│   ├── src/
│   │   ├── ansible_manager.py              # Runs Ansible playbooks
│   │   ├── ceph_joiner.py                  # Ceph deploy + join logic
│   │   ├── ceph_manager.py                 # Ceph cluster operations
│   │   ├── cloudinit.py                    # Cloud-init YAML generation
│   │   ├── cluster_api.py                  # HTTP API for topology (port 8199)
│   │   ├── cluster_coordinator.py          # Static coordinator model (heartbeat-based)
│   │   ├── config.py                       # Config/state load/save
│   │   ├── credentials.py                  # Password + SSH key generation
│   │   ├── ha_config_sync.py               # HA config synchronization
│   │   ├── heartbeat_client.py             # TCP heartbeat (follower)
│   │   ├── heartbeat_messages.py           # Heartbeat protocol messages
│   │   ├── heartbeat_server.py             # TCP heartbeat (coordinator)
│   │   ├── membership_registry.py          # Cluster membership tracking
│   │   ├── network_setup.py                # Runs network-config playbook
│   │   ├── node_discovery.py               # UDP broadcast node discovery
│   │   ├── node_event_handler.py           # Node add/remove event handling
│   │   ├── operation_lock.py               # Distributed operation locking
│   │   ├── provisioner.py                  # VM creation (libvirt)
│   │   ├── rebalancer.py                   # VM placement + migration
│   │   ├── vm_health_monitor.py            # VM health checks + recovery
│   │   ├── vm_lifecycle.py                 # VM provisioning orchestration
│   │   ├── vm_manager.py                   # libvirt VM operations
│   │   ├── vm_placement_registry.py        # VM-to-node mapping
│   │   └── watcher.py                      # Config file watcher (inotify)
│   │
│   ├── templates/                          # Cloud-init Jinja2 templates
│   │   ├── management.yaml.j2
│   │   ├── mysql.yaml.j2
│   │   ├── haproxy.yaml.j2
│   │   └── default.yaml.j2
│   │
│   └── playbooks/                          # Ansible playbooks + roles
│       ├── network-config.yml              # Network configuration
│       ├── ceph-storage.yml                # Ceph cluster deployment
│       ├── hypervisor-agent.yml            # Hypervisor agent setup
│       ├── management-server.yml           # Management VM configuration
│       ├── mysql-server.yml                # MySQL VM configuration
│       ├── haproxy-keepalived.yml          # HA load balancer
│       │
│       └── roles/
│           ├── cloudstack-network-config/     # Network bridging + bonding
│           │   └── tasks/
│           │       ├── main.yml
│           │       ├── load-config.yml
│           │       ├── verify-config.yml
│           │       ├── configure-management.yml
│           │       ├── configure-storage.yml
│           │       ├── create-bridge.yml        # Single interface → bridge
│           │       ├── create-bond-with-bridge.yml  # Bond → bridge
│           │       ├── create-bond.yml
│           │       ├── set-hostname.yml
│           │       ├── verify-network.yml
│           │       └── mark-complete.yml
│           │
│           ├── cloudstack-ceph/               # Ceph storage cluster
│           │   └── tasks/
│           │       ├── main.yml
│           │       ├── preflight.yml
│           │       ├── packages.yml
│           │       ├── bootstrap.yml       # cephadm bootstrap
│           │       ├── osd.yml             # Add OSD disks
│           │       ├── pools.yml           # RBD pool (cloudstack-primary)
│           │       ├── cephfs.yml          # CephFS (cloudstack-secondary)
│           │       ├── nfs-gateway.yml     # NFS-Ganesha for CephFS export
│           │       ├── client.yml          # Client keyring
│           │       └── verify.yml
│           │
│           ├── cloudstack-management/         # Management server VM
│           │   └── tasks/
│           │       ├── main.yml
│           │       ├── packages.yml
│           │       ├── database.yml
│           │       ├── setup.yml
│           │       ├── ha_sync.yml
│           │       ├── storage.yml         # Mounts primary/secondary storage
│           │       ├── systemvm.yml
│           │       └── verify.yml
│           │
│           ├── cloudstack-mysql/              # MySQL server VM
│           ├── cloudstack-hypervisor-agent/   # Hypervisor agent
│           └── cloudstack-haproxy/            # HAProxy + Keepalived (HA)
│
├── iso-builder/                            # Auto-installer ISO builder
│   ├── build-auto-installer.sh
│   └── Makefile
│
├── docs/                                   # Additional documentation
│   ├── ARCHITECTURE.md                     # Detailed system architecture
│   ├── CONTRIBUTING.md                     # Contributing guide
│   └── GLOSSARY.md                         # Glossary of terms
│
├── tests/                                  # Test suite
│   ├── conftest.py
│   ├── test_vcontroller_delegation.py
│   ├── test_nfs_ceph_skip_properties.py    # Property: Ceph skip when NFS
│   ├── test_nfs_extra_vars_properties.py   # Property: Ansible extra vars
│   ├── test_nfs_topology_properties.py     # Property: Topology response
│   ├── test_nfs_config_validation_properties.py  # Property: Config validation
│   ├── test_nfs_ip_validation_properties.py      # Property: IP validation
│   ├── test_nfs_join_merge_properties.py   # Property: Join config merge
│   ├── test_nfs_serialization_properties.py      # Property: Round-trip
│   ├── test_cluster_api_properties.py
│   ├── test_validation_properties.py
│   ├── test_merge_properties.py
│   └── ... (40+ test files)
│
└── README.md                               # This file
```


## Provisioning Flow (Create Mode)

The VController processes these steps sequentially when `mode: create`:

```
1. Network Configuration
   └─ Ansible: network-config.yml
      ├─ Create management bridge (single interface or bond)
      ├─ Create storage bridge (if storage_separate)
      └─ Set hostname

2. Ceph Storage (if storage_backend == "ceph")
   └─ Ansible: ceph-storage.yml
      ├─ cephadm bootstrap (single-host mode)
      ├─ Add OSD disks
      ├─ Create RBD pool (cloudstack-primary)
      ├─ Create CephFS (cloudstack-secondary) + MDS
      ├─ Deploy NFS gateway (NFS-Ganesha)
      ├─ Export CephFS as /export/secondary over NFS
      └─ Create client keyring
   [Skipped when storage_backend == "nfs" or "local"]

3. Hypervisor Agent
   └─ Ansible: hypervisor-agent.yml
      ├─ Configure libvirt
      ├─ Install agent packages
      └─ Configure firewall

4. VM Provisioning
   └─ VController creates VMs via libvirt + cloud-init
      ├─ Management server VM(s)
      ├─ MySQL server VM(s)
      └─ HAProxy VM (if HA mode)

5. Ansible Configuration
   └─ Configure each VM via Ansible
      ├─ management-server.yml → storage.yml mounts secondary via NFS
      ├─ mysql-server.yml
      └─ haproxy-keepalived.yml (if HA)

6. Transition to Active
   └─ mode set to "active", VM health monitor starts
```

## Provisioning Flow (Join Mode)

```
1. Network Configuration (same as create)
2. Hypervisor Agent deployment
3. Ceph Join (if storage_backend == "ceph")
   └─ Fetch ceph config from coordinator API
   └─ Add this node's OSD disks to existing cluster
   └─ Deploy MON and MDS daemons on new node
   [Skipped when storage_backend == "nfs"]
4. Mount system_reserved shared storage
5. Transition to Active
```

## Network Configuration

### Management Network

Every node gets a management bridge (`mgmtbr0`). The bridge holds the host IP and is used by VMs for network connectivity.

- Single interface: physical NIC enslaved directly to bridge
- Bonded: bond created first, then enslaved to bridge

### Storage Network (Optional)

When `storage_separate: true`, a second bridge (`storagebr0`) is created on a separate interface/bond for Ceph traffic.

### Bridge Creation (Single Interface)

The `create-bridge.yml` task:
1. Deletes all existing connections on the interface
2. Creates the bridge with the IP address
3. Creates a fresh ethernet connection as bridge slave (no IP on the interface)
4. Brings up slave first, then bridge

This ensures the physical interface has no IP of its own — only the bridge gets the IP.

## Ansible Roles Reference

### cloudstack-ceph

Deploys a Ceph cluster using cephadm. Creates RBD pool for primary storage, CephFS for secondary storage, and an NFS gateway to export CephFS.

| Variable | Default | Description |
|----------|---------|-------------|
| `ceph_public_network` | `""` | Ceph cluster network CIDR |
| `ceph_osd_disks` | `[]` | List of disk devices for OSDs |
| `ceph_mon_ip` | auto | Monitor IP address |

### cloudstack-management

Configures the CloudStack management server VM. Mounts storage based on `storage_backend`:

| Backend | Primary | Secondary |
|---------|---------|-----------|
| `ceph` | RBD (native CloudStack) | CephFS via NFS gateway (`ceph_mon_ip:/export/secondary`) |
| `local` | N/A | Local directory `/mnt/secondary` |
| `nfs` | NFS mount (`nfs_server_ip:/export/primary`) | NFS mount (`nfs_server_ip:/export/secondary`) |

| Variable | Default | Description |
|----------|---------|-------------|
| `storage_backend` | `"ceph"` | Storage backend: ceph, local, nfs |
| `ceph_mon_ip` | `""` | Ceph monitor / NFS gateway IP |
| `nfs_server_ip` | `""` | External NFS server IP |
| `mysql_host` | `"localhost"` | MySQL server address |

### cloudstack-hypervisor-agent

Configures the hypervisor host: libvirt, agent packages, firewall, network tuning.

| Variable | Default | Description |
|----------|---------|-------------|
| `management_ip` | `""` | Host management IP |
| `storage_backend` | `"ceph"` | Storage backend |
| `nfs_server_ip` | `""` | NFS server IP (when backend is nfs) |
| `ceph_mon_ip` | `""` | Ceph monitor IP |
| `mgmt_server_ip` | `"localhost"` | Management server address |

### cloudstack-network-config

Configures host networking: bridges, bonds, DNS, hostname.

### cloudstack-mysql

Deploys and configures MySQL server with replication support for HA.

### cloudstack-haproxy

Deploys HAProxy + Keepalived for HA mode VIP management.

## Cluster API

The coordinator node runs an HTTP API on port 8199 that exposes cluster topology to joining nodes:

```
GET /api/v1/cluster-config
```

Response includes: `cluster_name`, `storage_backend`, `nfs_server_ip`, `storage_separate`, `mgmt_server_ip`, `ceph_public_network`, bridge/bond names, DNS servers.

Access is restricted to cluster members (IPs in `known_hosts`). The `/api/v1/cluster-config` endpoint is public so new nodes can join.

## Testing

```bash
# Run all tests
pytest tests/ -v

# Run NFS storage backend property tests
pytest tests/test_nfs_*.py -v

# Run specific property test
pytest tests/test_nfs_ceph_skip_properties.py -v

# Run with Hypothesis statistics
pytest tests/ -v --hypothesis-show-statistics
```

Property-based tests use `hypothesis` with 100 examples per property. Eight correctness properties are tested:

1. Config validation (storage_backend enum + NFS key requirement)
2. NFS server IP validation (IPv4 dotted-quad)
3. Ceph operations skipped when storage_backend is NFS
4. Ansible extra_vars include NFS configuration
5. Cluster API topology response includes NFS fields
6. Join config merge propagates NFS server IP
7. YAML config round-trip preserves NFS configuration
8. JSON topology round-trip preserves NFS configuration

See [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md) for how to add new tests or extend the test suite.

## System Requirements

| | Minimum                | Recommended                                  |
|---|------------------------|----------------------------------------------|
| RAM | 16 GB                  | 24+ GB                                       |
| CPU | 12 cores                | 16+ cores                                    |
| Disk | 75 GB                  | 100+ GB (+ dedicated disks for Ceph OSDs)    |
| NIC | 1                      | 2+ (for bonding or separate storage network) |
| OS | Rocky Linux 9 / RHEL 9 |                                              |

> **Known Limitations:**
> - IPv6 is not currently supported. All IP configuration must use IPv4.
> - Only Rocky Linux 9 / RHEL 9 are supported as the host OS. Other distributions have not been tested.
> - The `local` storage backend does not support VM migration between nodes.

## Credentials

Auto-generated and stored at `/var/lib/vcontroller/credentials/`:

- `passwords.txt` — VM and MySQL passwords
- `vcontroller_rsa` / `vcontroller_rsa.pub` — SSH keys used for inter-node communication

Permissions: 600 (root only).

> **⚠️ Note:** The SSH key pair baked into the ISO is identical across all hosts built from the same ISO image. Rotate the key pair after installation in security-sensitive environments.

## Troubleshooting

```bash
# VController logs
journalctl -u vcontroller -f
tail -f /var/log/vcontroller.log

# Check VMs
virsh list --all

# Check network
nmcli connection show
bridge link show

# Check Ceph
ceph -s
ceph nfs cluster info cloudstack-nfs
ceph nfs export ls cloudstack-nfs

# Check NFS mounts (inside management VM)
df -h /mnt/secondary

# Reset provisioning state
vi /etc/cloudstack/state.yaml   # set flags to false
touch /etc/cloudstack/config.yaml

# Re-run specific playbook
ansible-playbook /opt/cloudstack/vcontroller/playbooks/ceph-storage.yml -e "..."

# Manual coordinator failover (if coordinator node is unreachable)
sudo cloudstack-failover-coordinator

# Migrate infrastructure VMs to another node
sudo cloudstack-migrate-infra-vms

# Expand Ceph with new OSD disks
sudo /opt/cloudstack/vcontroller/expand-ceph.sh
```

## Firewall Ports

| Port | Protocol | Purpose |
|------|----------|---------|
| 4321 | TCP | Cluster heartbeat |
| 8199 | TCP | Cluster API (topology) |
| 8080 | TCP | CloudStack management UI |
| 2049 | TCP | NFS (Ceph NFS gateway) |
| 6789 | TCP | Ceph monitor |
| 3300 | TCP | Ceph monitor v2 |
| 3306 | TCP | MySQL |
| 33061 | TCP | MySQL Group Replication |

## Further Reading

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — Detailed system architecture, component diagrams, HA layout, VM migration internals
- [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md) — Development setup, test guidelines, PR process
- [docs/GLOSSARY.md](docs/GLOSSARY.md) — Glossary of terms used throughout the project

## License

MIT
