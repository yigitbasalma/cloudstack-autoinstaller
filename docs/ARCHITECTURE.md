# Architecture

High-level architecture of the CloudStack Automated Installer.

## System Overview

The system follows a pipeline architecture: the TUI collects configuration, VController orchestrates provisioning through Ansible, and the result is a running CloudStack environment.

```
┌─────────┐      ┌─────────────────┐      ┌─────────────┐      ┌──────────────┐
│   TUI   │─────→│  config.yaml    │─────→│ VController │─────→│   Ansible    │
│ (Wizard)│      │ (file on disk)  │      │  (watcher)  │      │ (playbooks)  │
└─────────┘      └─────────────────┘      └─────────────┘      └──────────────┘
                                                                       │
                                                                       ▼
                                                              ┌──────────────────┐
                                                              │  CloudStack VMs  │
                                                              │  + Hypervisor    │
                                                              └──────────────────┘
```

1. **TUI** — Operator fills in cluster parameters (IPs, storage, mode).
2. **config.yaml** — Written to `/etc/cloudstack/config.yaml`. Acts as the contract between TUI and VController.
3. **VController** — Watches the config file via inotify. On change, runs the provisioning pipeline.
4. **Ansible** — Playbooks configure networking, storage, and VMs.
5. **VMs** — Management server, MySQL, and optionally HAProxy VMs are created via libvirt with cloud-init.

## Component Diagram

```
┌────────────────────────────────────────────────────────────────────────┐
│                           Physical Host                                 │
│                                                                        │
│  ┌──────────────────────────────────────────────────────────────────┐  │
│  │                        VController                                │  │
│  │                                                                   │  │
│  │  ┌──────────┐  ┌───────────────┐  ┌────────────────────────┐    │  │
│  │  │ Watcher  │  │ Provisioner   │  │ Cluster Coordinator    │    │  │
│  │  │(inotify) │  │ (libvirt VMs) │  │ (heartbeat + API)      │    │  │
│  │  └──────────┘  └───────────────┘  └────────────────────────┘    │  │
│  │                                                                   │  │
│  │  ┌──────────┐  ┌───────────────┐  ┌────────────────────────┐    │  │
│  │  │ Ansible  │  │ VM Health     │  │ Membership Registry    │    │  │
│  │  │ Manager  │  │ Monitor       │  │ (node tracking)        │    │  │
│  │  └──────────┘  └───────────────┘  └────────────────────────┘    │  │
│  └──────────────────────────────────────────────────────────────────┘  │
│                                                                        │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐  ┌────────────┐  │
│  │ mgmt VM     │  │ mysql VM    │  │ haproxy VM  │  │ Ceph OSDs  │  │
│  │ (CloudStack)│  │ (database)  │  │ (HA only)   │  │ (storage)  │  │
│  └─────────────┘  └─────────────┘  └─────────────┘  └────────────┘  │
│                                                                        │
│  ┌─────────────────────────────────────────────────────────────────┐  │
│  │  Network: mgmtbr0 (+ storagebr0, publicbr0, guestbr0 optional) │  │
│  └─────────────────────────────────────────────────────────────────┘  │
└────────────────────────────────────────────────────────────────────────┘
```

## Provisioning Pipeline (Create Mode)

When a node boots with `mode: create`, VController executes these steps in order:

```
┌──────────────┐     ┌──────────────┐     ┌──────────────┐
│   Network    │────→│    Ceph      │────→│  Hypervisor  │
│   Config     │     │   Deploy     │     │    Agent     │
│              │     │ (if ceph)    │     │              │
└──────────────┘     └──────────────┘     └──────────────┘
                                                 │
                                                 ▼
                     ┌──────────────┐     ┌──────────────┐
                     │   Ansible    │←────│     VM       │
                     │  Configure   │     │  Provision   │
                     │   each VM    │     │  (libvirt)   │
                     └──────────────┘     └──────────────┘
                            │
                            ▼
                     ┌──────────────┐
                     │   Active     │
                     │  (monitor)   │
                     └──────────────┘
```

Steps:
1. **Network** — Create management bridge (and optional storage bridge). Set hostname.
2. **Ceph** — Bootstrap cluster, add OSDs, create RBD pool, CephFS, NFS gateway. Skipped for `nfs` or `local` backends.
3. **Hypervisor Agent** — Configure libvirt, install agent packages, open firewall ports.
4. **VM Provisioning** — Create management, MySQL, and HAProxy VMs via libvirt with cloud-init ISOs.
5. **Ansible Configure** — Run per-VM playbooks (install CloudStack, configure MySQL, set up HAProxy).
6. **Active** — Set mode to `active`. VM health monitor begins periodic checks.

Each step sets a flag in `state.yaml`. If VController restarts, it resumes from the last incomplete step.

## Join Mode Flow

When a node boots with `mode: join`:

```
┌──────────────┐     ┌──────────────┐     ┌──────────────┐
│   Fetch      │────→│   Network    │────→│  Hypervisor  │
│  Topology    │     │   Config     │     │    Agent     │
│ (from coord) │     │              │     │              │
└──────────────┘     └──────────────┘     └──────────────┘
                                                 │
                                                 ▼
                     ┌──────────────┐     ┌──────────────┐
                     │   Active     │←────│  Ceph Join   │
                     │  (follower)  │     │ (if ceph)    │
                     └──────────────┘     └──────────────┘
```

1. **Fetch Topology** — Contact coordinator's cluster API (port 8199) to get storage backend, network config, DNS.
2. **Network** — Configure bridges/bonds matching the coordinator's topology.
3. **Hypervisor Agent** — Same as create mode.
4. **Ceph Join** — Add this node's OSD disks to the existing Ceph cluster. Deploy MON/MDS daemons. Skipped for non-Ceph backends.
5. **Active** — Register with coordinator via heartbeat. Begin accepting VM placements.

## Cluster Coordination

```
┌─────────────────────────────────────────────────────────┐
│                    Coordinator Node                       │
│                                                          │
│  ┌────────────────┐    ┌─────────────────────────────┐  │
│  │ Heartbeat      │    │ Cluster API (port 8199)     │  │
│  │ Server (:4321) │    │ GET /api/v1/cluster-config  │  │
│  └────────────────┘    └─────────────────────────────┘  │
│         ▲    ▲                                           │
└─────────│────│───────────────────────────────────────────┘
          │    │
    ┌─────┘    └─────┐
    │                 │
┌───┴───┐       ┌────┴──┐
│ Node B│       │ Node C│    (Followers)
│ HB    │       │ HB    │
│ Client│       │ Client│
└───────┘       └───────┘
```

- **Heartbeat**: TCP connections on port 4321. Followers send periodic heartbeats (default 5s). Coordinator detects node failure after timeout (default 30s).
- **Membership Registry**: Tracks which nodes are alive and what VMs they host.
- **VM Health Monitor**: Runs every 60s on the coordinator. Detects missing VMs and triggers recovery (restart or migrate).
- **Failover**: If the coordinator goes down, a manual failover script promotes a follower.

## Storage Backends

```
┌─────────────────────────────────────────────────────────────────┐
│                      Storage Options                              │
├─────────────────────┬─────────────────────┬─────────────────────┤
│        Ceph         │        NFS          │       Local         │
├─────────────────────┼─────────────────────┼─────────────────────┤
│ Primary:  RBD pool  │ Primary:  NFS mount │ Primary:  N/A       │
│ Secondary: CephFS   │ Secondary: NFS mount│ Secondary: local dir│
│   via NFS gateway   │   (external server) │                     │
├─────────────────────┼─────────────────────┼─────────────────────┤
│ Multi-node, HA      │ External dependency │ Single-node only    │
│ Self-contained      │ Operator-managed    │ Testing/dev         │
└─────────────────────┴─────────────────────┴─────────────────────┘
```

### Ceph Data Flow

```
Hypervisor Host                         Management VM
┌───────────────────────┐              ┌──────────────────────┐
│ Ceph Cluster          │              │                      │
│ ├─ RBD pool ──────────│── libvirt ──→│ Primary storage      │
│ ├─ CephFS             │              │                      │
│ │   └─ NFS-Ganesha ───│── NFS ─────→│ /mnt/secondary       │
│ └─ OSD disks (sdb..)  │              │ (nfs-utils only)     │
└───────────────────────┘              └──────────────────────┘
```

## HA Architecture

In HA mode, multiple management and MySQL VMs are deployed behind a load balancer:

```
                    ┌─────────────┐
                    │   Clients   │
                    └──────┬──────┘
                           │
                    ┌──────▼──────┐
                    │     VIP     │  (Keepalived VRRP)
                    └──────┬──────┘
                           │
              ┌────────────┼────────────┐
              ▼            ▼            ▼
       ┌────────────┐ ┌────────────┐ ┌────────────┐
       │  HAProxy 1 │ │  HAProxy 2 │ │  HAProxy 3 │
       │ (active)   │ │ (standby)  │ │ (standby)  │
       └─────┬──────┘ └─────┬──────┘ └─────┬──────┘
             │               │               │
             └───────────────┼───────────────┘
                             │
              ┌──────────────┼──────────────┐
              ▼              ▼              ▼
       ┌────────────┐ ┌────────────┐ ┌────────────┐
       │   Mgmt 1   │ │   Mgmt 2   │ │   Mgmt 3   │
       └────────────┘ └────────────┘ └────────────┘
              │              │              │
       ┌────────────┐ ┌────────────┐ ┌────────────┐
       │  MySQL 1   │ │  MySQL 2   │ │  MySQL 3   │
       │ (primary)  │ │ (replica)  │ │ (replica)  │
       └────────────┘ └────────────┘ └────────────┘
```

- **Keepalived** manages the VIP via VRRP. One HAProxy is active; others are standby.
- **HAProxy** distributes HTTP traffic (port 8080) across management servers.
- **MySQL** uses Group Replication for data consistency across 3 nodes.

## Network Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                        Physical Host                              │
│                                                                   │
│  ┌─────────────────────────────────────────────────────────────┐ │
│  │ mgmtbr0 (management bridge — always present)                │ │
│  │   IP: host_ip/prefix  GW: host_gw                           │ │
│  │   Slaves: eno1 (or bond-mgmt if bonded)                     │ │
│  │   Connected: mgmt VM, mysql VM, haproxy VM, heartbeat       │ │
│  └─────────────────────────────────────────────────────────────┘ │
│                                                                   │
│  ┌─────────────────────────────────────────────────────────────┐ │
│  │ storagebr0 (storage bridge — optional, if storage_separate) │ │
│  │   IP: storage_ip/prefix                                      │ │
│  │   Slaves: eno2 (or bond-storage if bonded)                  │ │
│  │   Used for: Ceph OSD replication traffic                    │ │
│  └─────────────────────────────────────────────────────────────┘ │
│                                                                   │
│  ┌─────────────────────────────────────────────────────────────┐ │
│  │ publicbr0 (public bridge — optional, configured via TUI)    │ │
│  │   IP: public_ip/prefix                                       │ │
│  │   Slaves: eno3 (or bond-public if bonded)                   │ │
│  │   Used for: CloudStack public/internet traffic              │ │
│  └─────────────────────────────────────────────────────────────┘ │
│                                                                   │
│  ┌─────────────────────────────────────────────────────────────┐ │
│  │ guestbr0 (guest bridge — optional, configured via TUI)      │ │
│  │   IP: (typically none — L2 only)                             │ │
│  │   Slaves: eno4 (or bond-guest if bonded)                    │ │
│  │   Used for: CloudStack guest VM traffic isolation           │ │
│  └─────────────────────────────────────────────────────────────┘ │
│                                                                   │
│  Physical NICs: eno1, eno2, eno3, eno4, ...                      │
└─────────────────────────────────────────────────────────────────┘
```

- **mgmtbr0** is always created. Carries management traffic, VM connectivity, and cluster heartbeat.
- **storagebr0** is optional. When `storage_separate: true`, Ceph replication traffic uses a dedicated network for performance isolation.
- **publicbr0** is optional. When configured, carries CloudStack public/internet-facing traffic on a dedicated network.
- **guestbr0** is optional. When configured, carries CloudStack guest VM traffic isolated from management.
- Bridges are created via NetworkManager (`nmcli`). The physical interface loses its IP — only the bridge holds an address.
- Bonding (802.3ad or active-backup) is supported for all bridges. Each bridge can have a corresponding bond (`bond-mgmt`, `bond-storage`, `bond-public`, `bond-guest`).
- Optional bridges (public, guest) are configured via the TUI during initial setup.

## Shared Storage

VM disk images are stored on a shared mount point so that all nodes in the cluster can access them for migration and failover.

```
┌─────────────────────────────────────────────────────────────────┐
│                    Shared Storage Backends                        │
├─────────────────────┬─────────────────────┬─────────────────────┤
│        NFS          │       CephFS        │       Local         │
├─────────────────────┼─────────────────────┼─────────────────────┤
│ /mnt/system_reserved│ /mnt/system_reserved│ /var/lib/libvirt/   │
│ nfs_server:/export/ │ CephFS mount of     │   images            │
│   system_reserved   │ /system_reserved    │ (no shared access)  │
├─────────────────────┼─────────────────────┼─────────────────────┤
│ Multi-node capable  │ Multi-node capable  │ Single-node only    │
│ External NFS server │ Self-contained      │ No migration        │
└─────────────────────┴─────────────────────┴─────────────────────┘
```

- For NFS and Ceph backends, VM disks live on `/mnt/system_reserved`.
- For local backend, disks fall back to `/var/lib/libvirt/images` (no cross-node access).
- A systemd override on `libvirtd.service` (`RequiresMountsFor=/mnt/system_reserved`) ensures libvirt does not start VMs until the shared storage mount is available.

## VM Migration

VMs are migrated between nodes using **cold migration** — the VM is shut down before being moved.

```
Source Node                              Destination Node
┌──────────────────┐                    ┌──────────────────┐
│ 1. Shutdown VM   │                    │                  │
│ 2. Copy disk ────│───── md5 verify ──→│ 3. Define VM     │
│                  │                    │ 4. Start VM      │
│ 6. Undefine VM   │←── verify ok ─────│ 5. Health check  │
│                  │                    │ 7. Gratuitous ARP│
└──────────────────┘                    └──────────────────┘
```

- On shared storage (NFS/Ceph), step 2 (disk copy) is skipped — both nodes already see the same disk.
- The process is wrapped in a **MigrationContext** that tracks each step. If any step fails, the context enables rollback: the VM is restarted on the source node and the partial state on the destination is cleaned up.
- MySQL VMs receive special handling: Group Replication role is checked, and replicas are preferred for migration to avoid primary failover.
