# Feature: nfs-storage-backend, Property 1: Config validation — storage_backend enum and NFS key requirement
"""
Property-based test: Config validation — storage_backend enum and NFS key requirement.

For any config dictionary, validation should pass if and only if storage_backend
is one of {"ceph", "local", "nfs"}, AND when storage_backend == "nfs",
nfs_server_ip is present and is a valid IPv4 address.  When storage_backend is
"ceph" or "local", the config should be valid regardless of whether
nfs_server_ip is present.

**Validates: Requirements 2.1, 2.2, 2.3**
"""

import importlib
import importlib.util
import os

from hypothesis import given, settings
from hypothesis import strategies as st

# ---------------------------------------------------------------------------
# Direct import from tui/src/validation.py using importlib (same pattern as
# other test files) to avoid namespace conflicts.
# ---------------------------------------------------------------------------
_validation_path = os.path.join(
    os.path.dirname(__file__), "..", "tui", "src", "validation.py"
)
_spec = importlib.util.spec_from_file_location("tui_validation", _validation_path)
_validation_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_validation_mod)

validate_storage_config = _validation_mod.validate_storage_config
validate_ip = _validation_mod.validate_ip

VALID_BACKENDS = {"ceph", "local", "nfs"}


# ---------------------------------------------------------------------------
# Reference oracle
# ---------------------------------------------------------------------------

def reference_validate_storage_config(config: dict) -> bool:
    """Reference oracle implementing the same invariant independently.

    Returns True iff:
    - storage_backend is one of {"ceph", "local", "nfs"}, AND
    - when storage_backend == "nfs", nfs_server_ip is present, is a non-empty
      string, and is a valid IPv4 address.
    """
    backend = config.get("storage_backend")
    if backend not in VALID_BACKENDS:
        return False

    if backend == "nfs":
        nfs_ip = config.get("nfs_server_ip")
        if not nfs_ip or not isinstance(nfs_ip, str):
            return False
        # Inline IPv4 check: four dot-separated octets in [0, 255]
        parts = nfs_ip.split(".")
        if len(parts) != 4:
            return False
        try:
            if not all(0 <= int(p) <= 255 for p in parts):
                return False
        except ValueError:
            return False

    return True


# ---------------------------------------------------------------------------
# Hypothesis strategies
# ---------------------------------------------------------------------------

# Valid IPv4 addresses
valid_ipv4 = st.tuples(
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}")

# Random text that may or may not be a valid IP
random_text = st.text(
    alphabet=st.characters(
        whitelist_categories=("L", "N", "P", "S"),
        whitelist_characters="./",
        max_codepoint=127,
    ),
    min_size=0,
    max_size=30,
)

# storage_backend values: mix of valid and invalid
storage_backend_strategy = st.one_of(
    st.sampled_from(["ceph", "local", "nfs"]),
    random_text,
)

# nfs_server_ip values: valid IPv4, random text, or None/missing
nfs_server_ip_strategy = st.one_of(
    valid_ipv4,
    random_text,
    st.none(),
)

# Full config dict strategy
config_strategy = st.fixed_dictionaries(
    {"storage_backend": storage_backend_strategy},
    optional={"nfs_server_ip": nfs_server_ip_strategy},
)


# ---------------------------------------------------------------------------
# Property test
# ---------------------------------------------------------------------------

@given(config=config_strategy)
@settings(max_examples=100)
def test_property1_config_validation_matches_oracle(config):
    """
    **Validates: Requirements 2.1, 2.2, 2.3**

    For any random config dict with a random storage_backend value and an
    optional nfs_server_ip, validate_storage_config returns True if and only
    if the reference oracle agrees.
    """
    actual = validate_storage_config(config)
    expected = reference_validate_storage_config(config)
    assert actual == expected, (
        f"validate_storage_config({config!r}) = {actual}, oracle = {expected}"
    )
