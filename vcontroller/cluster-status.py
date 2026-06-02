#!/usr/bin/env python3
"""
CloudStack Cluster Status Monitor
Shows current cluster nodes and VM distribution
"""

import sys
import time
from src.node_discovery import NodeDiscovery
from src.rebalancer import VMRebalancer


def format_bytes(bytes_val):
    """Format bytes to human readable"""
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if bytes_val < 1024.0:
            return f"{bytes_val:.1f}{unit}"
        bytes_val /= 1024.0
    return f"{bytes_val:.1f}PB"


def print_cluster_status():
    """Print current cluster status"""
    print("=" * 80)
    print("CloudStack Cluster Status")
    print("=" * 80)
    print()
    
    # Initialize discovery
    discovery = NodeDiscovery()
    discovery.start()
    
    # Wait for discovery
    print("Discovering nodes...")
    time.sleep(3)
    
    # Get all nodes
    nodes = discovery.get_all_nodes()
    
    print(f"\nTotal Nodes: {len(nodes)}")
    print()
    
    # Print node information
    for i, node in enumerate(sorted(nodes, key=lambda x: x['ip']), 1):
        print(f"Node {i}: {node['ip']} ({node.get('hostname', 'unknown')})")
        
        resources = node.get('resources', {})
        if resources:
            print(f"  CPU: {resources.get('cpu_count', 'N/A')} cores "
                  f"({resources.get('cpu_percent', 0):.1f}% used)")
            
            mem_total = resources.get('memory_total', 0)
            mem_avail = resources.get('memory_available', 0)
            mem_used = mem_total - mem_avail
            print(f"  Memory: {format_bytes(mem_used)} / {format_bytes(mem_total)} "
                  f"({resources.get('memory_percent', 0):.1f}% used)")
            
            disk_total = resources.get('disk_total', 0)
            disk_free = resources.get('disk_free', 0)
            disk_used = disk_total - disk_free
            print(f"  Disk: {format_bytes(disk_used)} / {format_bytes(disk_total)} used")
        
        print()
    
    # Get VM distribution
    print("-" * 80)
    print("VM Distribution")
    print("-" * 80)
    print()
    
    rebalancer = VMRebalancer()
    distribution = rebalancer.get_vm_distribution(nodes)
    
    for node_ip, vms in sorted(distribution.items()):
        hostname = next((n['hostname'] for n in nodes if n['ip'] == node_ip), 'unknown')
        print(f"{node_ip} ({hostname}):")
        
        if vms:
            for vm in sorted(vms):
                print(f"  - {vm}")
        else:
            print("  (no VMs)")
        print()
    
    discovery.stop()
    
    print("=" * 80)


if __name__ == "__main__":
    try:
        print_cluster_status()
    except KeyboardInterrupt:
        print("\nInterrupted")
        sys.exit(0)
    except Exception as e:
        print(f"Error: {e}")
        sys.exit(1)
