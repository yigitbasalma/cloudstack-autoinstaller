# Operations Guide

Day-to-day operations reference for cluster administrators.

## Graceful Node Shutdown

Always use the dedicated shutdown command — never raw `shutdown` or `reboot`:

```bash
sudo cloudstack-graceful-shutdown          # power off
sudo cloudstack-graceful-shutdown --reboot  # reboot instead of power off
```

**What it does:**

1. Migrates all running VMs on this node to a peer node (cold migration).
2. Sets Ceph OSD flags `noout` and `norebalance` to prevent unnecessary data movement.
3. Stops all Ceph daemons on this node.
4. Shuts down (or reboots) the host.

**Shutdown guards** are installed that intercept raw `shutdown` and `reboot` commands. If you attempt a raw shutdown, the guard will block it and remind you to use the graceful command.

To bypass the guard (emergency only):

```bash
sudo shutdown --force
sudo reboot --force
```

**On next boot**, a oneshot systemd service automatically unsets the Ceph `noout` and `norebalance` flags so the cluster resumes normal rebalancing.

---

## Coordinator Failover

### Manual Failover

```bash
sudo cloudstack-failover-coordinator <new-coordinator-ip>
```

This must be run on the **current** coordinator. The 7-step process:

1. Stop VController and cluster services on the current coordinator.
2. Transfer cluster state (membership registry, VM placement map) to the new coordinator.
3. Update local config to mark this node as a follower.
4. Update the new coordinator's config to mark it as coordinator.
5. Start VController on the new coordinator in coordinator mode.
6. Restart VController on this node (now a follower) pointing to the new coordinator.
7. Notify all reachable followers to update their coordinator address.

### Automatic Failover

Heartbeat-based detection also exists. If the coordinator becomes unreachable (30s timeout), a follower can be automatically promoted. After automatic failover, any followers that were unreachable during the event need a manual config update to point to the new coordinator:

```bash
# On the unreachable follower, update coordinator address
sudo vi /etc/cloudstack/config.yaml   # change coordinator_ip
sudo systemctl restart vcontroller
```

---

## VM Migration

### Manual Migration

```bash
sudo cloudstack-manual-failover [options]
```

**Options:**

| Flag | Description |
|------|-------------|
| `--vm NAME` | Migrate a specific VM by name |
| `--target IP` | Destination node IP |
| `--source IP` | Source node IP (default: this node) |
| `--all` | Migrate all VMs from source |
| `--list` | List VMs eligible for migration |

### Migration Process

1. Shut down the VM on the source node.
2. Copy the disk image to the destination (with md5 verification).
3. Define the VM on the destination node (libvirt XML).
4. Start the VM on the destination.
5. Verify the VM is running and healthy.
6. Undefine the VM on the source node.
7. Send a gratuitous ARP to update network switches.

### Shared Storage Optimization

When using shared storage (NFS or Ceph), the disk copy step is **skipped** — both nodes already have access to the same disk image. This makes migration nearly instant.

### MySQL VM Handling

Migration of MySQL VMs has special logic:

- Checks the MySQL Group Replication role (primary vs. replica).
- Prefers migrating **replica** nodes to minimize disruption.
- If only the primary is available for migration, triggers a Group Replication failover first so the primary role moves to another node before migration.

---

## VM Distribution

View which VMs are running on which nodes:

```bash
sudo cloudstack-vm-distribution
```

**Output format:**

```
Node: 10.0.0.1 (host1) [coordinator]
  ● mgmt-1        running
  ● mysql-1       running
  ○ haproxy-1     shut off

Node: 10.0.0.2 (host2) [follower]
  ● mgmt-2        running
  ● mysql-2       running
```

Legend: `●` running, `○` shut off.

---

## Ceph Expansion

Add new nodes to an existing Ceph cluster:

```bash
sudo cloudstack-expand-ceph <node-ip> [<node-ip> ...]
```

**What it does:**

- Adds the specified nodes to the Ceph cluster.
- Deploys OSD daemons on available disks of each new node.
- When 3 or more nodes are present, automatically increases the replication factor to 3 for data durability.

---

## Zone Configuration

Configure a CloudStack zone from a YAML definition file:

```bash
sudo cloudstack-configure-zone [--config /path/to/region.yml]
```

**Options:**

| Flag | Description |
|------|-------------|
| `--config PATH` | Path to region YAML file (default: auto-detected) |
| `--dry-run` | Show what would be configured without making changes |
| `--skip-hosts` | Skip host registration |
| `--skip-k8s` | Skip Kubernetes service offering setup |

The region YAML defines: zone, pod, cluster, hosts, primary/secondary storage, network offerings, and compute offerings. The tool uses CloudMonkey (`cmk`) CLI to interact with the CloudStack API.

---

## VM Teardown and Recreation

Destroy VMs and clean up their resources:

```bash
sudo cloudstack-destroy-vms [vm-name ...]
```

This command:

- Shuts down and undefines the specified VMs.
- Removes disk images and cloud-init ISOs.
- Resets the provisioning state in `state.yaml`.

After VController is restarted, it detects the missing VMs and **automatically recreates** them from the current `config.yaml`. This is useful for reprovisioning VMs with updated configuration.

---

## Shared Storage (system_reserved)

VM disk images are stored on a shared mount point accessible by all nodes in the cluster.

### Mount Point

| Backend | Path | Source |
|---------|------|--------|
| NFS | `/mnt/system_reserved` | `nfs_server_ip:/export/system_reserved` |
| Ceph | `/mnt/system_reserved` | CephFS `/system_reserved` directory |
| Local | `/var/lib/libvirt/images` | Local filesystem (no shared storage) |

### libvirtd Integration

A systemd override is installed for `libvirtd.service`:

```ini
[Unit]
RequiresMountsFor=/mnt/system_reserved
```

This ensures libvirtd does not start (and attempt to boot VMs) until the shared storage mount is available.

---

## Network Architecture

The cluster supports up to 4 network bridges and 4 corresponding bonds:

| Bridge | Bond | Purpose | Required |
|--------|------|---------|----------|
| `mgmtbr0` | `bond-mgmt` | Management, heartbeat, VM connectivity | Always |
| `storagebr0` | `bond-storage` | Ceph OSD replication traffic | Optional |
| `publicbr0` | `bond-public` | CloudStack public/internet traffic | Optional |
| `guestbr0` | `bond-guest` | CloudStack guest VM traffic | Optional |

- Default bond mode: **active-backup**.
- Bridges are created via NetworkManager (`nmcli`).
- The physical interface loses its IP — only the bridge holds an address.
- Optional bridges (public, guest) are configured via the TUI during initial setup.

---

## Monitoring

### VController Logs

```bash
journalctl -u vcontroller -f
```

### VM Health Monitor

Runs every 60 seconds on the coordinator. Detects VMs that have stopped unexpectedly and triggers restart or migration.

### Cluster API

```
GET http://<coordinator>:8199/api/v1/cluster-config
```

Returns the current cluster topology, node membership, and VM placement.

### Heartbeat

- Protocol: TCP
- Port: 4321
- Interval: 5 seconds
- Timeout: 30 seconds (node considered dead after 6 missed heartbeats)

---

## Troubleshooting

### Node Not Joining the Cluster

Check that firewall ports are open between all nodes:

- **4321** — Heartbeat (TCP)
- **8199** — Cluster API (TCP)

```bash
sudo firewall-cmd --list-ports
```

### VMs Not Starting After Reboot

Verify the shared storage mount is available:

```bash
mountpoint /mnt/system_reserved
```

If not mounted, check NFS/Ceph connectivity and remount:

```bash
sudo mount -a
```

### Ceph Degraded After Node Restart

The `noout` and `norebalance` flags should be automatically unset on boot. If they persist:

```bash
ceph osd unset noout
ceph osd unset norebalance
```

Then check cluster health:

```bash
ceph status
```

### VM Migration Slow

Migration bandwidth is intentionally limited to ~100 MB/s to protect heartbeat traffic from being starved during large disk copies. This is expected behavior for VMs with large disks.
