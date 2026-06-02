# Contributing

Thanks for your interest in contributing to the CloudStack Automated Installer.

## Development Environment

1. Clone the repository
2. Install Python 3.8+ and create a virtual environment:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```
3. Install dependencies:
   ```bash
   pip install -r vcontroller/requirements.txt
   pip install -r tui/requirements.txt
   pip install pytest hypothesis
   ```

## Project Structure

The project has three main components:

- **`tui/`** — Terminal UI wizard (curses-based) for collecting cluster configuration
- **`vcontroller/`** — Orchestrator service: provisioning, cluster coordination, health monitoring
- **`iso-builder/`** — Scripts and kickstart files for building the auto-installer ISO

See the [README](../README.md) for a detailed breakdown of each component.

## Running Tests

```bash
# Run the full test suite
pytest tests/ -v

# Run a specific test file
pytest tests/test_nfs_ceph_skip_properties.py -v

# Run with verbose hypothesis output
pytest tests/ -v --hypothesis-show-statistics
```

## Code Style

- **Python**: 3.8+ compatible. Standard library preferred where possible.
- **Ansible**: YAML playbooks and roles under `vcontroller/playbooks/`.
- **Templates**: Jinja2 templates for cloud-init configs under `vcontroller/templates/`.
- Keep functions focused and testable. Avoid deep nesting.

## Testing Guidelines

- **Property-based tests** (Hypothesis) for configuration validation, serialization round-trips, and invariant checking.
- **Unit tests** (pytest) for individual functions and edge cases.
- New features should include tests. Bug fixes should include a regression test.
- Tests live in the `tests/` directory. Name files `test_<feature>.py`.

## Pull Request Guidelines

1. Create a feature branch from `main`.
2. Keep commits focused — one logical change per commit.
3. Ensure all tests pass (`pytest tests/ -v`).
4. Write a clear PR description explaining what changed and why.
5. If adding a new storage backend or cluster feature, update the README.

## Reporting Issues

When filing a bug report, include:
- Rocky Linux / RHEL version
- Output of `journalctl -u vcontroller --no-pager -n 50`
- Contents of `/etc/cloudstack/config.yaml` (redact passwords/IPs if needed)
- Contents of `/etc/cloudstack/state.yaml`
