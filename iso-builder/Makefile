# CloudStack Auto-Installer ISO Builder Makefile

.PHONY: all build verify clean help install-deps

ISO_NAME = CloudStack-AutoInstaller.iso

all: build

help:
	@echo "CloudStack Auto-Installer ISO Builder"
	@echo ""
	@echo "Targets:"
	@echo "  make build        - Build auto-installer ISO"
	@echo "  make verify       - Verify ISO integrity"
	@echo "  make clean        - Clean build artifacts"
	@echo "  make install-deps - Install build dependencies"
	@echo "  make help         - Show this help"
	@echo ""

install-deps:
	@echo "Installing build dependencies..."
	dnf install -y xorriso syslinux curl rsync createrepo_c dnf-plugins-core libvirt-devel ansible
	@echo "Dependencies installed"

build:
	@echo "Building CloudStack Auto-Installer ISO..."
	@if [ "$$(id -u)" -ne 0 ]; then \
		echo "Error: Must run as root. Use: sudo make build"; \
		exit 1; \
	fi
	./build-auto-installer.sh

verify:
	@echo "Verifying ISO..."
	@if [ ! -f "$(ISO_NAME)" ]; then \
		echo "Error: ISO not found. Run 'make build' first"; \
		exit 1; \
	fi
	@if [ -f "$(ISO_NAME).sha256" ]; then \
		sha256sum -c $(ISO_NAME).sha256 && echo "✓ ISO verified successfully"; \
	else \
		echo "Checksum file not found"; \
	fi

clean:
	@echo "Cleaning build artifacts..."
	rm -rf auto-installer-work/
	rm -f Rocky-*.iso
	@echo "Clean complete"

distclean: clean
	@echo "Removing generated ISO..."
	rm -f $(ISO_NAME) $(ISO_NAME).sha256 $(ISO_NAME).md5
	@echo "Distclean complete"
