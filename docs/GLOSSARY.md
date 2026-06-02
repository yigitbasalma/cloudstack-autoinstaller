# Glossary

Terms and abbreviations used throughout this project.

| Term | Definition |
|------|------------|
| **VController** | Orchestrator service that manages VM provisioning, cluster coordination, and health monitoring. Runs as a systemd service on each node. |
| **TUI** | Terminal User Interface — curses-based installation wizard that collects cluster configuration from the operator. |
| **Coordinator** | The master node that runs the heartbeat server and cluster API. Responsible for VM placement decisions and topology distribution. |
| **Follower** | A node that connects to the coordinator via heartbeat. Receives topology updates and hosts VMs as assigned. |
| **Cloud-init** | VM initialization mechanism for hostname, network, and user configuration. Templates are rendered from Jinja2 and attached as ISO images to VMs. |
| **Ceph** | Distributed storage system used for primary (RBD) and secondary (CephFS) storage. Deployed via cephadm. |
| **RBD** | RADOS Block Device — Ceph block storage used for CloudStack primary storage. VMs use RBD volumes for their root and data disks. |
| **CephFS** | Ceph Filesystem — used for CloudStack secondary storage, exported via NFS gateway. Stores ISOs, templates, and snapshots. |
| **NFS Gateway** | NFS-Ganesha service that exports CephFS as NFS shares. Allows the management VM to access secondary storage without Ceph client packages. |
| **OSD** | Object Storage Daemon — Ceph storage daemon running on dedicated disks. Each physical disk becomes one OSD. |
| **HAProxy** | Load balancer used in HA mode to distribute traffic across management servers. Runs inside a dedicated VM. |
| **Keepalived** | VRRP daemon that manages the Virtual IP (VIP) for HA. Ensures the VIP floats to a healthy HAProxy instance. |
| **VIP** | Virtual IP address shared between HAProxy nodes for high availability. Clients connect to this single address regardless of which backend is active. |
| **Bridge** | Linux network bridge (e.g., `mgmtbr0`) that connects VMs to the physical network. Created by the network-config Ansible role. |
| **Bond** | Link aggregation of multiple physical NICs for redundancy. Optionally created before the bridge for fault-tolerant networking. |
| **TOPOLOGY_FIELDS** | Set of cluster-wide configuration keys propagated to joining nodes via the cluster API (storage backend, network config, DNS, etc.). |
| **SystemVM** | CloudStack system virtual machine template used for virtual routers, SSVM (Secondary Storage VM), and CPVM (Console Proxy VM). |
| **system_reserved** | Shared storage mount point (`/mnt/system_reserved`) where VM disk images are stored for NFS and Ceph backends. Enables cross-node VM migration without disk copy. |
| **Graceful Shutdown** | Ordered shutdown process that migrates all VMs to a peer node, sets Ceph safety flags, and stops daemons before powering off. Invoked via `cloudstack-graceful-shutdown`. |
| **Shutdown Guard** | Wrapper scripts installed on each node that intercept raw `shutdown` and `reboot` commands, redirecting operators to use the graceful shutdown process instead. Bypassed with `--force`. |
| **Cold Migration** | VM migration method that shuts down the VM, copies the disk image (with md5 verification) to the destination, and restarts the VM there. Disk copy is skipped on shared storage. |
| **Group Replication** | MySQL high availability mechanism using synchronous replication across 3 nodes. Provides automatic failover and data consistency for the CloudStack database. |
| **CloudMonkey (cmk)** | Apache CloudStack CLI tool used for zone configuration, API key management, and programmatic interaction with the CloudStack management server. |
