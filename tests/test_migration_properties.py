# Feature: vcontroller-refactor, Property 5: Rollback executes in reverse order
# Feature: vcontroller-refactor, Property 6: Rollback resilience
"""
Property-based tests for MigrationContext rollback behavior.

Validates: Requirements 4.1, 4.6
"""

import sys
import os
import types
from unittest.mock import MagicMock, patch

# Stub out libvirt (system dependency) before importing rebalancer
if "libvirt" not in sys.modules:
    sys.modules["libvirt"] = MagicMock()

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "vcontroller"))
for _k in list(sys.modules.keys()):
    if _k.startswith("src.") or _k == "src":
        sys.modules.pop(_k, None)

from hypothesis import given, settings
from hypothesis import strategies as st

from src.rebalancer import MigrationStep, MigrationContext

# Get a reference to the rebalancer module for patching
import importlib
_rebalancer_mod = importlib.import_module('src.rebalancer')


# --- Hypothesis strategies ---

# Generate step names as short alphabetic strings
step_name = st.text(
    alphabet=st.characters(whitelist_categories=("L", "N"), whitelist_characters="_-"),
    min_size=1,
    max_size=20,
)

# Generate a non-empty list of step names (1 to 15 steps)
step_names_list = st.lists(step_name, min_size=1, max_size=15)


# --- Property 5: Rollback Executes in Reverse Order ---


@given(names=step_names_list)
@settings(max_examples=25)
def test_property5_rollback_reverse_order(names):
    """
    **Validates: Requirements 4.1**

    For any sequence of N completed migration steps recorded in a
    MigrationContext, calling rollback() SHALL invoke each step's rollback
    function exactly once, in reverse order of recording.
    """
    call_order = []

    ctx = MigrationContext(vm_name="test-vm", source="10.0.0.1", dest="10.0.0.2")

    for name in names:
        # Each rollback_fn appends its name to call_order when invoked
        # Use default arg to capture current value of name in the closure
        ctx.record(MigrationStep(
            name=name,
            rollback_fn=lambda n=name: call_order.append(n),
        ))

    ctx.rollback()

    # Verify each rollback was called exactly once, in reverse order
    assert call_order == list(reversed(names))


@given(names=step_names_list)
@settings(max_examples=25)
def test_property5_each_rollback_called_exactly_once(names):
    """
    **Validates: Requirements 4.1**

    For any sequence of N completed migration steps, rollback() SHALL invoke
    each step's rollback function exactly once (total call count == N).
    """
    call_counts = {}

    ctx = MigrationContext(vm_name="test-vm", source="10.0.0.1", dest="10.0.0.2")

    for i, name in enumerate(names):
        key = f"{name}_{i}"  # unique key per step position
        call_counts[key] = 0

        def make_fn(k):
            def fn():
                call_counts[k] += 1
            return fn

        ctx.record(MigrationStep(name=name, rollback_fn=make_fn(key)))

    ctx.rollback()

    # Each step's rollback was called exactly once
    for key, count in call_counts.items():
        assert count == 1, f"Step {key} was called {count} times, expected 1"

    # Total calls == number of steps
    assert sum(call_counts.values()) == len(names)


# --- Property 6: Rollback Resilience ---


@given(
    names=st.lists(step_name, min_size=2, max_size=15),
    data=st.data(),
)
@settings(max_examples=25)
def test_property6_rollback_continues_on_failure(names, data):
    """
    **Validates: Requirements 4.6**

    For any sequence of migration steps where K of the rollback functions
    raise exceptions, calling rollback() SHALL still attempt all remaining
    rollback functions (not short-circuit on failure).
    """
    n = len(names)
    # Draw a random set of indices that will fail
    fail_indices = data.draw(
        st.lists(st.integers(min_value=0, max_value=n - 1), unique=True, min_size=1, max_size=n)
    )
    fail_set = set(fail_indices)

    attempted = []

    ctx = MigrationContext(vm_name="test-vm", source="10.0.0.1", dest="10.0.0.2")

    for i, name in enumerate(names):
        def make_fn(idx, step_name):
            def fn():
                attempted.append(step_name)
                if idx in fail_set:
                    raise RuntimeError(f"Rollback failed for {step_name}")
            return fn

        ctx.record(MigrationStep(name=name, rollback_fn=make_fn(i, name)))

    ctx.rollback()

    # ALL steps must have been attempted, regardless of failures
    assert len(attempted) == n
    # The order must be reverse of recording
    assert attempted == list(reversed(names))


@given(
    names=st.lists(step_name, min_size=1, max_size=15),
)
@settings(max_examples=25)
def test_property6_all_failures_still_attempts_all(names):
    """
    **Validates: Requirements 4.6**

    Even when ALL rollback functions raise exceptions, rollback() SHALL
    attempt every single one without short-circuiting.
    """
    attempted = []

    ctx = MigrationContext(vm_name="test-vm", source="10.0.0.1", dest="10.0.0.2")

    for name in names:
        def make_fn(step_name):
            def fn():
                attempted.append(step_name)
                raise RuntimeError(f"Rollback failed for {step_name}")
            return fn

        ctx.record(MigrationStep(name=name, rollback_fn=make_fn(name)))

    ctx.rollback()

    # All steps must have been attempted
    assert len(attempted) == len(names)
    assert attempted == list(reversed(names))


@given(
    names=st.lists(step_name, min_size=2, max_size=15),
    data=st.data(),
)
@settings(max_examples=25)
def test_property6_failures_are_logged(names, data):
    """
    **Validates: Requirements 4.6**

    For any sequence of migration steps where K rollback functions raise
    exceptions, rollback() SHALL log each failure.
    """
    n = len(names)
    fail_indices = data.draw(
        st.lists(st.integers(min_value=0, max_value=n - 1), unique=True, min_size=1, max_size=n)
    )
    fail_set = set(fail_indices)

    ctx = MigrationContext(vm_name="test-vm", source="10.0.0.1", dest="10.0.0.2")

    for i, name in enumerate(names):
        def make_fn(idx, step_name):
            def fn():
                if idx in fail_set:
                    raise RuntimeError(f"Simulated failure for {step_name}")
            return fn

        ctx.record(MigrationStep(name=name, rollback_fn=make_fn(i, name)))

    with patch.object(_rebalancer_mod, "log") as mock_log:
        ctx.rollback()

        # Each failing step should produce exactly one log call
        assert mock_log.call_count == len(fail_set)

        # Each log call should mention the failing step's name
        logged_messages = [call.args[0] for call in mock_log.call_args_list]
        for i in fail_indices:
            step_name = names[i]
            assert any(
                step_name in msg for msg in logged_messages
            ), f"Expected log message mentioning step '{step_name}'"
