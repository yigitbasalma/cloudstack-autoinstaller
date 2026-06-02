"""
VM management and libvirt domain creation
"""

import libvirt
import logging
from typing import Dict, Optional

from .config import LogLevel


def get_vm_name(role: str, index: int = 0) -> str:
    """Generate VM name
    
    Args:
        role: VM role (management, mysql, etc.)
        index: VM index (1-based, e.g. 1 for standalone, 1-3 for HA)
    
    Returns:
        VM name like 'cloudstack-management-1' or 'cloudstack-mysql-2'
    """
    if index > 0:
        return f"cloudstack-{role}-{index}"
    else:
        return f"cloudstack-{role}"


def create_vm_xml(vm_name: str, disk_path: str, cloudinit_iso: str, 
                  memory_mb: int = 4096, vcpus: int = 2, bridge: str = 'virbr0',
                  secondary_bridge: str = None) -> str:
    """Generate libvirt XML for VM
    
    Args:
        vm_name: Name of the VM
        disk_path: Path to VM disk image
        cloudinit_iso: Path to cloud-init ISO
        memory_mb: Memory in MB
        vcpus: Number of virtual CPUs
        bridge: Primary network bridge to use (default: virbr0)
        secondary_bridge: Optional secondary network bridge for storage network
    """
    
    # Check if KVM is available
    import os
    kvm_available = os.path.exists('/dev/kvm')
    domain_type = 'kvm' if kvm_available else 'qemu'
    cpu_mode = 'host-model'  # Use host-model for better compatibility
    
    if secondary_bridge:
        logging.info(f"Creating VM with domain type: {domain_type}, primary bridge: {bridge}, secondary bridge: {secondary_bridge}")
    else:
        logging.info(f"Creating VM with domain type: {domain_type}, bridge: {bridge}")
    
    # Build CPU topology (1 socket, N cores, 1 thread per core)
    cpu_topology = f"""  <cpu mode='{cpu_mode}'>
    <topology sockets='1' cores='{vcpus}' threads='1'/>
  </cpu>"""
    
    # Build CPU pinning for better performance
    cpu_pinning = ""
    if vcpus <= 8:  # Only pin if we have reasonable number of vCPUs
        vcpu_pins = "\n".join([f"    <vcpupin vcpu='{i}' cpuset='{i}'/>" for i in range(vcpus)])
        cpu_pinning = f"""  <cputune>
{vcpu_pins}
  </cputune>"""
    
    # Build network interfaces XML with multi-queue
    network_interfaces = f"""    <!-- Primary network interface -->
    <interface type='bridge'>
      <source bridge='{bridge}'/>
      <model type='virtio'/>
      <driver name='vhost' queues='{min(vcpus, 4)}'/>
    </interface>"""
    
    if secondary_bridge:
        network_interfaces += f"""
    
    <!-- Secondary network interface (storage) -->
    <interface type='bridge'>
      <source bridge='{secondary_bridge}'/>
      <model type='virtio'/>
      <driver name='vhost' queues='{min(vcpus, 4)}'/>
    </interface>"""
    
    # Build disk XML
    disk_xml_type = 'file'
    disk_driver_xml = f"<driver name='qemu' type='qcow2' cache='none' io='native' iothread='1' queues='{min(vcpus, 4)}'/>"
    disk_source_xml = f"<source file='{disk_path}'/>"

    xml = f"""<domain type='{domain_type}'>
  <name>{vm_name}</name>
  <memory unit='MiB'>{memory_mb}</memory>
  <vcpu placement='static'>{vcpus}</vcpu>
  <os>
    <type arch='x86_64' machine='q35'>hvm</type>
    <boot dev='hd'/>
  </os>
  <features>
    <acpi/>
    <apic/>
  </features>
{cpu_topology}
{cpu_pinning}
  <clock offset='utc'/>
  <on_poweroff>destroy</on_poweroff>
  <on_reboot>restart</on_reboot>
  <on_crash>destroy</on_crash>
  <devices>
    <emulator>/usr/libexec/qemu-kvm</emulator>
    
    <!-- Main disk with I/O threading -->
    <disk type='{disk_xml_type}' device='disk'>
      {disk_driver_xml}
      {disk_source_xml}
      <target dev='vda' bus='virtio'/>
    </disk>
    
    <!-- Cloud-init ISO (using SATA for q35 compatibility) -->
    <disk type='file' device='cdrom'>
      <driver name='qemu' type='raw'/>
      <source file='{cloudinit_iso}'/>
      <target dev='sda' bus='sata'/>
      <readonly/>
    </disk>
    
{network_interfaces}
    
    <!-- Console -->
    <console type='pty'>
      <target type='serial' port='0'/>
    </console>
    
    <!-- Graphics -->
    <graphics type='vnc' port='-1' autoport='yes' listen='127.0.0.1'/>
    
    <!-- Video -->
    <video>
      <model type='cirrus'/>
    </video>
  </devices>
  <iothreads>1</iothreads>
</domain>"""
    
    return xml


def create_and_start_vm(conn: libvirt.virConnect, vm_name: str, 
                       disk_path: str, cloudinit_iso: str,
                       memory_mb: int = 4096, vcpus: int = 2, bridge: str = 'virbr0',
                       secondary_bridge: str = None) -> bool:
    """Create and start a VM with proper error handling
    
    Args:
        conn: Libvirt connection
        vm_name: Name of the VM
        disk_path: Path to VM disk image
        cloudinit_iso: Path to cloud-init ISO
        memory_mb: Memory in MB
        vcpus: Number of virtual CPUs
        bridge: Primary network bridge to use (default: virbr0)
        secondary_bridge: Optional secondary network bridge for storage network
    """
    
    try:
        # Verify connection is healthy
        try:
            conn.getVersion()
        except libvirt.libvirtError as e:
            logging.error(f"Libvirt connection unhealthy: {e}")
            raise
        
        # Check if VM already exists
        try:
            dom = conn.lookupByName(vm_name)
            
            # Ensure autostart is enabled
            if dom.autostart() == 0:
                dom.setAutostart(1)
                logging.info(f"Enabled autostart for existing VM: {vm_name}")
            
            if dom.isActive():
                logging.info(f"VM {vm_name} is already running")
                return True
            else:
                logging.info(f"Starting existing VM: {vm_name}")
                try:
                    dom.create()
                    logging.info(f"✓ VM {vm_name} started successfully")
                    return True
                except libvirt.libvirtError as e:
                    logging.error(f"Failed to start existing VM {vm_name}: {e}")
                    # Undefine the broken domain so we can recreate it
                    logging.info(f"Removing broken VM definition for {vm_name} to recreate...")
                    try:
                        dom.undefine()
                    except libvirt.libvirtError:
                        pass
                    # Fall through to create a new VM
        except libvirt.libvirtError:
            pass  # VM doesn't exist, create it
        
        # Generate XML with specified bridge(s)
        xml = create_vm_xml(vm_name, disk_path, cloudinit_iso, memory_mb, vcpus, bridge, secondary_bridge)
        
        # Create and start VM
        if secondary_bridge:
            logging.info(f"Creating VM: {vm_name} on bridges {bridge} and {secondary_bridge}")
        else:
            logging.info(f"Creating VM: {vm_name} on bridge {bridge}")
        dom = conn.defineXML(xml)
        
        # Enable autostart so VM starts on host reboot
        dom.setAutostart(1)
        logging.info(f"Enabled autostart for VM: {vm_name}")
        
        # Start the VM
        dom.create()
        
        if secondary_bridge:
            logging.info(f"✓ VM {vm_name} created and started successfully on {bridge} and {secondary_bridge}")
        else:
            logging.info(f"✓ VM {vm_name} created and started successfully on {bridge}")
        return True
        
    except libvirt.libvirtError as e:
        logging.error(f"Libvirt error creating VM {vm_name}: {e}")
        return False
    except Exception as e:
        logging.error(f"Failed to create/start VM {vm_name}: {e}")
        return False


def get_vm_status(conn: libvirt.virConnect, vm_name: str) -> Dict:
    """Get VM status with error handling"""
    try:
        # Verify connection
        conn.getVersion()
        
        dom = conn.lookupByName(vm_name)
        state, _ = dom.state()
        
        state_map = {
            libvirt.VIR_DOMAIN_RUNNING: 'running',
            libvirt.VIR_DOMAIN_BLOCKED: 'blocked',
            libvirt.VIR_DOMAIN_PAUSED: 'paused',
            libvirt.VIR_DOMAIN_SHUTDOWN: 'shutdown',
            libvirt.VIR_DOMAIN_SHUTOFF: 'shutoff',
            libvirt.VIR_DOMAIN_CRASHED: 'crashed',
        }
        
        return {
            'exists': True,
            'state': state_map.get(state, 'unknown'),
            'active': dom.isActive()
        }
    except libvirt.libvirtError as e:
        logging.debug(f"VM {vm_name} not found or error: {e}")
        return {
            'exists': False,
            'state': 'not_found',
            'active': False
        }
