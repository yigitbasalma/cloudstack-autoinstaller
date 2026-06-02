"""
Network configuration via Ansible playbooks.

Extracted from VController.configure_network (Requirement 1.1).
"""

import logging
import os
import subprocess

from .ansible_manager import AnsibleManager


class NetworkSetup:
    """Configure network interfaces using Ansible.

    Accepts an ``AnsibleManager`` instance so the playbook directory is
    determined by the caller (dependency injection).
    """

    def __init__(self, ansible_manager: AnsibleManager):
        self.ansible_manager = ansible_manager

    def configure(self, config: dict) -> bool:
        """Configure network interfaces using Ansible playbook.

        This is a direct extraction of ``VController.configure_network``.
        The behaviour is identical: run the ``network-config.yml`` playbook
        locally and log the resulting network topology.

        Args:
            config: The cluster configuration dictionary.

        Returns:
            True on success, False on failure.
        """
        logging.info("Running network configuration playbook...")

        try:
            playbook_path = os.path.join(
                self.ansible_manager.playbook_dir, 'network-config.yml'
            )

            if not os.path.exists(playbook_path):
                logging.error(f"Playbook not found: {playbook_path}")
                return False

            cmd = [
                'ansible-playbook',
                '-i', 'localhost,',
                '--connection=local',
                playbook_path,
            ]

            logging.info(f"Running playbook: {' '.join(cmd)}")

            result = subprocess.run(cmd, capture_output=True, text=True)

            if result.returncode == 0:
                logging.info("=" * 60)
                logging.info("✓ Network configuration completed!")
                logging.info("=" * 60)

                if config.get('mgmt_bond'):
                    logging.info(
                        f"Management: bond-mgmt → mgmtbr0 ({config.get('host_ip')})"
                    )
                else:
                    logging.info(
                        f"Management: {config.get('mgmt_interfaces', ['N/A'])[0]}"
                        f" → mgmtbr0 ({config.get('host_ip')})"
                    )

                if config.get('storage_separate'):
                    if config.get('storage_bond'):
                        logging.info(
                            f"Storage: bond-storage → storagebr0"
                            f" ({config.get('storage_ip')}) [Ceph]"
                        )
                    else:
                        logging.info(
                            f"Storage: {config.get('storage_interfaces', ['N/A'])[0]}"
                            f" → storagebr0 ({config.get('storage_ip')}) [Ceph]"
                        )

                logging.info("=" * 60)
                logging.info(f"Playbook output:\n{result.stdout}")
                return True
            else:
                logging.error("Network configuration playbook failed")
                logging.error(f"Error output:\n{result.stderr}")
                return False

        except Exception as e:
            logging.error(
                f"Error running network configuration: {e}", exc_info=True
            )
            return False
