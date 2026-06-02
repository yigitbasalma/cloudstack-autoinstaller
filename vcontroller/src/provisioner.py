"""
VM provisioner using KVM and cloud-init
"""

import os
import subprocess
import libvirt
import hashlib
import logging
import time
import socket
from typing import Dict, Optional

from .config import (
    log, LogLevel, IMAGE_PATH, VM_BASE_PATH, ROCKY_IMAGE_URL, 
    ROCKY_IMAGE_NAME, ROCKY_IMAGE_CHECKSUM_URL, MACHINE_IMAGES_PATH, 
    load_state, save_state, VM_READY_TIMEOUT, VM_READY_CHECK_INTERVAL,
    get_vm_base_path,
)
from .cloudinit import generate_cloud_init


class VMProvisionerError(Exception):
    """Custom exception for VM provisioner errors"""
    pass


class VMProvisioner:
    """Provision VMs using KVM"""
    
    def __init__(self):
        self.conn = None
        self._connect()
    
    def _connect(self):
        """Connect to libvirt with health check"""
        try:
            if self.conn:
                # Check if connection is still alive
                try:
                    self.conn.getVersion()
                    logging.debug("Libvirt connection is healthy")
                    return
                except libvirt.libvirtError:
                    logging.warning("Libvirt connection lost, reconnecting...")
                    self.conn = None
            
            self.conn = libvirt.open('qemu:///system')
            logging.info("Connected to libvirt")
        except Exception as e:
            logging.error(f"Failed to connect to libvirt: {e}")
            raise VMProvisionerError(f"Libvirt connection failed: {e}")
    
    def ensure_connection(self):
        """Ensure libvirt connection is healthy"""
        try:
            if not self.conn:
                self._connect()
            else:
                # Test connection
                self.conn.getVersion()
        except libvirt.libvirtError:
            logging.warning("Connection test failed, reconnecting...")
            self._connect()
    
    def verify_image_checksum(self, image_path: str) -> bool:
        """Verify downloaded image checksum"""
        try:
            logging.info("Verifying image checksum...")
            
            # Download checksum file
            checksum_file = f"{image_path}.CHECKSUM"
            try:
                subprocess.run([
                    'curl', '-L', '-o', checksum_file, ROCKY_IMAGE_CHECKSUM_URL
                ], check=True, capture_output=True, timeout=30)
            except subprocess.CalledProcessError as e:
                logging.warning(f"Failed to download checksum file: {e}")
                return False
            
            # Parse checksum file to find our image
            expected_checksum = None
            with open(checksum_file, 'r') as f:
                for line in f:
                    if 'GenericCloud-Base' in line and 'SHA256' in line:
                        parts = line.split('=')
                        if len(parts) >= 2:
                            expected_checksum = parts[1].strip().split()[0]
                            break
            
            if not expected_checksum:
                logging.warning("Could not find checksum in CHECKSUM file")
                return False
            
            # Calculate actual checksum
            logging.info("Calculating SHA256 checksum...")
            sha256_hash = hashlib.sha256()
            with open(image_path, "rb") as f:
                for byte_block in iter(lambda: f.read(4096), b""):
                    sha256_hash.update(byte_block)
            
            actual_checksum = sha256_hash.hexdigest()
            
            # Compare
            if actual_checksum.lower() == expected_checksum.lower():
                logging.info("✓ Checksum verification passed")
                return True
            else:
                logging.error(f"✗ Checksum mismatch! Expected: {expected_checksum}, Got: {actual_checksum}")
                return False
                
        except Exception as e:
            logging.warning(f"Checksum verification failed: {e}")
            return False
    
    def download_base_image(self, config: Optional[Dict] = None) -> bool:
        """Download or copy Rocky Linux base image with checksum verification"""
        os.makedirs(IMAGE_PATH, exist_ok=True)
        image_path = os.path.join(IMAGE_PATH, ROCKY_IMAGE_NAME)
        
        if os.path.exists(image_path):
            logging.info(f"Base image already exists: {image_path}")
            return True
        
        # First try to copy from /opt/machine-images (from ISO)
        if os.path.exists(MACHINE_IMAGES_PATH):
            import glob
            qcow2_files = glob.glob(f"{MACHINE_IMAGES_PATH}/*.qcow2")
            if qcow2_files:
                iso_image_path = qcow2_files[0]
                logging.info(f"Copying base image from ISO: {iso_image_path}")
                try:
                    subprocess.run([
                        'cp', iso_image_path, image_path
                    ], check=True)
                    logging.info(f"Copied base image to {image_path}")
                    # Skip checksum for ISO images (assumed trusted)
                    return True
                except subprocess.CalledProcessError as e:
                    logging.error(f"Failed to copy image from ISO: {e}")
        
        # Fallback: download from internet
        logging.info(f"Downloading base image from {ROCKY_IMAGE_URL}")
        try:
            subprocess.run([
                'curl', '-L', '-o', image_path, ROCKY_IMAGE_URL
            ], check=True)
            logging.info(f"Downloaded base image to {image_path}")
            
            # Verify checksum
            if not self.verify_image_checksum(image_path):
                logging.error("Image checksum verification failed, removing image")
                os.remove(image_path)
                raise VMProvisionerError("Downloaded image failed checksum verification")
            
            return True
        except subprocess.CalledProcessError as e:
            logging.error(f"Failed to download image: {e}")
            raise VMProvisionerError(f"Image download failed: {e}")
    
    def create_vm_disk(self, vm_name: str, size_gb: int = 50, config: Optional[Dict] = None) -> str:
        """Create VM disk from base image with better performance"""
        base_image = os.path.join(IMAGE_PATH, ROCKY_IMAGE_NAME)
        vm_base = get_vm_base_path(config)
        vm_disk = os.path.join(vm_base, f"{vm_name}.qcow2")
        
        if os.path.exists(vm_disk):
            logging.info(f"VM disk already exists: {vm_disk}")
            return vm_disk
        
        logging.info(f"Creating VM disk: {vm_disk}")
        
        # Use qemu-img convert + resize: creates a standalone disk from the base image
        # and resizes it to the desired size. The guest OS (cloud-init/growpart)
        # handles partition expansion on first boot.
        logging.info("Creating VM disk from base image...")
        try:
            # Convert base image to new disk with preallocation
            subprocess.run([
                'qemu-img', 'convert', '-f', 'qcow2', '-O', 'qcow2',
                '-o', 'preallocation=metadata',
                base_image, vm_disk
            ], check=True)
            
            # Resize the disk to desired size
            subprocess.run([
                'qemu-img', 'resize', vm_disk, f'{size_gb}G'
            ], check=True)
            
            logging.info(f"Created VM disk: {vm_disk} ({size_gb}G)")
            return vm_disk
        except subprocess.CalledProcessError as e:
            logging.error(f"qemu-img convert method failed: {e}")
            # Clean up partial disk
            if os.path.exists(vm_disk):
                os.remove(vm_disk)
        
        # Fallback to backing file (slower but reliable)
        logging.warning("Falling back to backing file method")
        try:
            subprocess.run([
                'qemu-img', 'create', '-f', 'qcow2',
                '-F', 'qcow2', '-b', base_image,
                vm_disk, f'{size_gb}G'
            ], check=True)
            logging.info(f"Created VM disk with backing file: {vm_disk}")
            return vm_disk
        except subprocess.CalledProcessError as e:
            raise VMProvisionerError(f"All disk creation methods failed: {e}")



    
    def create_cloud_init_iso(self, vm_name: str, config: Dict) -> str:
        """Create cloud-init ISO with embedded packages"""
        vm_base = get_vm_base_path(config)
        iso_path = os.path.join(vm_base, f"{vm_name}-cloudinit.iso")
        
        if os.path.exists(iso_path):
            logging.info(f"Cloud-init ISO already exists: {iso_path}")
            return iso_path
        
        logging.info(f"Creating cloud-init ISO: {iso_path}")
        
        # Generate cloud-init files
        user_data, meta_data = generate_cloud_init(vm_name, config)
        
        # Create temp directory
        import tempfile
        with tempfile.TemporaryDirectory() as tmpdir:
            # Write cloud-init files
            with open(os.path.join(tmpdir, 'user-data'), 'w') as f:
                f.write(user_data)
            with open(os.path.join(tmpdir, 'meta-data'), 'w') as f:
                f.write(meta_data)
            
            # Copy offline packages to ISO
            packages_src = '/var/lib/vcontroller/offline-packages'
            if os.path.exists(packages_src):
                logging.info("Including offline packages in cloud-init ISO...")
                packages_dst = os.path.join(tmpdir, 'packages')
                import shutil
                shutil.copytree(packages_src, packages_dst)
                
                # Create repository metadata if not exists
                repodata_path = os.path.join(packages_dst, 'repodata')
                if not os.path.exists(repodata_path):
                    logging.info("Creating repository metadata...")
                    subprocess.run(['createrepo', packages_dst], check=True, 
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            
            # Create ISO
            subprocess.run([
                'xorriso', '-as', 'mkisofs',
                '-output', iso_path,
                '-volid', 'cidata', '-joliet', '-rock',
                tmpdir
            ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        
        logging.info(f"Created cloud-init ISO: {iso_path}")
        return iso_path
    
    def wait_for_vm_ready(self, vm_ip: str, timeout: int = VM_READY_TIMEOUT) -> bool:
        """Wait for VM to be ready (SSH accessible)"""
        logging.info(f"Waiting for VM {vm_ip} to be ready (timeout: {timeout}s)...")
        
        start_time = time.time()
        attempt = 0
        
        while time.time() - start_time < timeout:
            attempt += 1
            try:
                # Try to connect to SSH port
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.settimeout(5)
                result = sock.connect_ex((vm_ip, 22))
                sock.close()
                
                if result == 0:
                    logging.info(f"✓ VM {vm_ip} is ready (attempt {attempt})")
                    # Give it a few more seconds for cloud-init to complete
                    time.sleep(10)
                    return True
                
            except Exception as e:
                logging.debug(f"Connection attempt {attempt} failed: {e}")
            
            logging.debug(f"VM not ready yet, waiting... (attempt {attempt})")
            time.sleep(VM_READY_CHECK_INTERVAL)
        
        logging.error(f"✗ VM {vm_ip} did not become ready within {timeout}s")
        return False
