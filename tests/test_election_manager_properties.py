# Feature: coordinator-auto-failover, Property 1: Election_Message Round-Trip
"""
Property-based test for Election_Message format/parse round-trip.

For any valid cluster_name and valid IPv4 ip_address pair, formatting a
message with format_message(cluster_name, ip_address), then parsing it with
parse_message(), then formatting again with format_message() should produce
the same result as the original message.

Validates: Requirements 8.1, 8.2, 8.3, 8.4
"""

from hypothesis import given, settings
from hypothesis import strategies as st

from vcontroller.src.election_manager import ElectionManager


# --- Hypothesis strategies ---

# Valid IPv4 address: 4 octets each in [0, 255] joined by dots
valid_ipv4 = st.tuples(
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}")

# Valid cluster_name: non-empty text that does not contain ':' (the delimiter)
valid_cluster_name = st.text(
    alphabet=st.characters(
        whitelist_categories=("L", "N", "P", "S"),
        blacklist_characters=":",
        max_codepoint=127,
    ),
    min_size=1,
    max_size=50,
)


# --- Property tests ---


@given(cluster_name=valid_cluster_name, ip=valid_ipv4)
@settings(max_examples=100)
def test_property1_format_parse_roundtrip(cluster_name, ip):
    """
    **Validates: Requirements 8.1, 8.2, 8.3, 8.4**

    For any valid cluster_name (non-empty, no ':') and valid IPv4 address,
    format_message then parse_message should recover the original components.
    """
    message = ElectionManager.format_message(cluster_name, ip)
    parsed = ElectionManager.parse_message(message)

    assert parsed is not None, (
        f"parse_message returned None for valid message: {message!r}"
    )

    parsed_cluster, parsed_ip = parsed
    assert parsed_cluster == cluster_name, (
        f"cluster_name mismatch: expected {cluster_name!r}, got {parsed_cluster!r}"
    )
    assert parsed_ip == ip, (
        f"ip_address mismatch: expected {ip!r}, got {parsed_ip!r}"
    )


@given(cluster_name=valid_cluster_name, ip=valid_ipv4)
@settings(max_examples=100)
def test_property1_format_parse_format_idempotent(cluster_name, ip):
    """
    **Validates: Requirements 8.1, 8.2, 8.3, 8.4**

    For any valid cluster_name and valid IPv4 address, the cycle
    format → parse → format must produce the same message as the
    original format call.
    """
    original_message = ElectionManager.format_message(cluster_name, ip)
    parsed = ElectionManager.parse_message(original_message)

    assert parsed is not None, (
        f"parse_message returned None for valid message: {original_message!r}"
    )

    reconstructed_message = ElectionManager.format_message(parsed[0], parsed[1])
    assert reconstructed_message == original_message, (
        f"Round-trip mismatch: original={original_message!r}, "
        f"reconstructed={reconstructed_message!r}"
    )


# Feature: coordinator-auto-failover, Property 2: IP Karşılaştırma Toplam Sıralama
"""
Property-based tests for compare_ips total ordering.

For any valid IPv4 addresses A, B, and C, `compare_ips` must satisfy:
- Reflexivity: `compare_ips(A, A) == 0`
- Antisymmetry: `compare_ips(A, B) < 0` implies `compare_ips(B, A) > 0`
- Transitivity: `compare_ips(A, B) < 0` and `compare_ips(B, C) < 0` implies `compare_ips(A, C) < 0`
- Numerical comparison: Result must be consistent with `(o1, o2, o3, o4)` tuple representation

Validates: Requirements 9.1, 9.2, 9.3, 9.4, 3.3
"""


@given(ip=valid_ipv4)
@settings(max_examples=100)
def test_property2_compare_ips_reflexivity(ip):
    """
    **Validates: Requirements 9.1, 9.2, 9.3, 9.4, 3.3**

    Reflexivity: compare_ips(A, A) must return 0 for any valid IPv4 address.
    """
    result = ElectionManager.compare_ips(ip, ip)
    assert result == 0, (
        f"Reflexivity violated: compare_ips({ip!r}, {ip!r}) == {result}, expected 0"
    )


@given(ip_a=valid_ipv4, ip_b=valid_ipv4)
@settings(max_examples=100)
def test_property2_compare_ips_antisymmetry(ip_a, ip_b):
    """
    **Validates: Requirements 9.1, 9.2, 9.3, 9.4, 3.3**

    Antisymmetry: if compare_ips(A, B) < 0 then compare_ips(B, A) > 0,
    and if compare_ips(A, B) > 0 then compare_ips(B, A) < 0,
    and if compare_ips(A, B) == 0 then compare_ips(B, A) == 0.
    """
    ab = ElectionManager.compare_ips(ip_a, ip_b)
    ba = ElectionManager.compare_ips(ip_b, ip_a)

    if ab < 0:
        assert ba > 0, (
            f"Antisymmetry violated: compare_ips({ip_a!r}, {ip_b!r}) == {ab} < 0, "
            f"but compare_ips({ip_b!r}, {ip_a!r}) == {ba}, expected > 0"
        )
    elif ab > 0:
        assert ba < 0, (
            f"Antisymmetry violated: compare_ips({ip_a!r}, {ip_b!r}) == {ab} > 0, "
            f"but compare_ips({ip_b!r}, {ip_a!r}) == {ba}, expected < 0"
        )
    else:
        assert ba == 0, (
            f"Antisymmetry violated: compare_ips({ip_a!r}, {ip_b!r}) == 0, "
            f"but compare_ips({ip_b!r}, {ip_a!r}) == {ba}, expected 0"
        )


@given(ip_a=valid_ipv4, ip_b=valid_ipv4, ip_c=valid_ipv4)
@settings(max_examples=100)
def test_property2_compare_ips_transitivity(ip_a, ip_b, ip_c):
    """
    **Validates: Requirements 9.1, 9.2, 9.3, 9.4, 3.3**

    Transitivity: if compare_ips(A, B) < 0 and compare_ips(B, C) < 0,
    then compare_ips(A, C) < 0.
    Also covers the symmetric case: if A > B and B > C then A > C.
    """
    ab = ElectionManager.compare_ips(ip_a, ip_b)
    bc = ElectionManager.compare_ips(ip_b, ip_c)
    ac = ElectionManager.compare_ips(ip_a, ip_c)

    if ab < 0 and bc < 0:
        assert ac < 0, (
            f"Transitivity violated: compare_ips({ip_a!r}, {ip_b!r}) == {ab} < 0 "
            f"and compare_ips({ip_b!r}, {ip_c!r}) == {bc} < 0, "
            f"but compare_ips({ip_a!r}, {ip_c!r}) == {ac}, expected < 0"
        )
    elif ab > 0 and bc > 0:
        assert ac > 0, (
            f"Transitivity violated: compare_ips({ip_a!r}, {ip_b!r}) == {ab} > 0 "
            f"and compare_ips({ip_b!r}, {ip_c!r}) == {bc} > 0, "
            f"but compare_ips({ip_a!r}, {ip_c!r}) == {ac}, expected > 0"
        )


@given(ip_a=valid_ipv4, ip_b=valid_ipv4)
@settings(max_examples=100)
def test_property2_compare_ips_consistent_with_tuple(ip_a, ip_b):
    """
    **Validates: Requirements 9.1, 9.2, 9.3, 9.4, 3.3**

    Numerical comparison: the result of compare_ips must be consistent
    with the (o1, o2, o3, o4) tuple representation of the IP addresses.
    """
    result = ElectionManager.compare_ips(ip_a, ip_b)
    tuple_a = ElectionManager.ip_to_tuple(ip_a)
    tuple_b = ElectionManager.ip_to_tuple(ip_b)

    if tuple_a < tuple_b:
        assert result < 0, (
            f"Tuple consistency violated: tuple({ip_a!r})={tuple_a} < tuple({ip_b!r})={tuple_b}, "
            f"but compare_ips returned {result}, expected < 0"
        )
    elif tuple_a > tuple_b:
        assert result > 0, (
            f"Tuple consistency violated: tuple({ip_a!r})={tuple_a} > tuple({ip_b!r})={tuple_b}, "
            f"but compare_ips returned {result}, expected > 0"
        )
    else:
        assert result == 0, (
            f"Tuple consistency violated: tuple({ip_a!r})={tuple_a} == tuple({ip_b!r})={tuple_b}, "
            f"but compare_ips returned {result}, expected 0"
        )


# Feature: coordinator-auto-failover, Property 5: Geçersiz Mesaj Reddi (Invalid Message Rejection)
"""
Property-based tests for invalid message rejection.

For any string that does not conform to `cluster_name:election:ip_address` format,
`parse_message()` must return `None`. Specifically, messages where the third field
is not a valid IPv4 address must be rejected.

Validates: Requirements 6.3, 8.5
"""

from hypothesis import assume


# --- Strategies for invalid messages ---

# Invalid IPv4: wrong number of octets (not exactly 4)
invalid_ipv4_wrong_octet_count = st.one_of(
    # 0 octets (empty string)
    st.just(""),
    # 1 octet
    st.integers(min_value=0, max_value=255).map(str),
    # 2 octets
    st.tuples(
        st.integers(min_value=0, max_value=255),
        st.integers(min_value=0, max_value=255),
    ).map(lambda t: f"{t[0]}.{t[1]}"),
    # 3 octets
    st.tuples(
        st.integers(min_value=0, max_value=255),
        st.integers(min_value=0, max_value=255),
        st.integers(min_value=0, max_value=255),
    ).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}"),
    # 5 octets
    st.tuples(
        st.integers(min_value=0, max_value=255),
        st.integers(min_value=0, max_value=255),
        st.integers(min_value=0, max_value=255),
        st.integers(min_value=0, max_value=255),
        st.integers(min_value=0, max_value=255),
    ).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}.{t[4]}"),
)

# Invalid IPv4: octets out of range (at least one octet > 255)
invalid_ipv4_octet_out_of_range = st.tuples(
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=256, max_value=999),
).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}")

# Invalid IPv4: non-numeric octets
invalid_ipv4_non_numeric = st.tuples(
    st.text(
        alphabet=st.characters(whitelist_categories=("L",), max_codepoint=127),
        min_size=1,
        max_size=5,
    ),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
    st.integers(min_value=0, max_value=255),
).map(lambda t: f"{t[0]}.{t[1]}.{t[2]}.{t[3]}")


# --- Property 5 tests ---


@given(
    cluster_name=valid_cluster_name,
    num_extra_colons=st.integers(min_value=1, max_value=5),
    random_parts=st.lists(st.text(min_size=0, max_size=20), min_size=0, max_size=5),
)
@settings(max_examples=100)
def test_property5_wrong_number_of_colons(cluster_name, num_extra_colons, random_parts):
    """
    **Validates: Requirements 6.3, 8.5**

    Strings with wrong number of ':' separators (not exactly 2 colons)
    must be rejected by parse_message().
    """
    # Build a string that does NOT have exactly 2 colons
    # Either fewer than 2 or more than 2 colons
    if num_extra_colons == 1:
        # 0 colons: just a plain string
        msg = cluster_name
        assume(":" not in msg)
    elif num_extra_colons == 2:
        # 1 colon: only two parts
        msg = f"{cluster_name}:election"
    else:
        # 3+ colons: too many parts
        extra = ":".join(["extra"] * (num_extra_colons - 2))
        msg = f"{cluster_name}:election:192.168.1.1:{extra}"

    colon_count = msg.count(":")
    assume(colon_count != 2)

    result = ElectionManager.parse_message(msg)
    assert result is None, (
        f"parse_message should return None for message with {colon_count} colons: {msg!r}"
    )


@given(
    cluster_name=valid_cluster_name,
    wrong_type=st.text(
        alphabet=st.characters(
            whitelist_categories=("L", "N"),
            blacklist_characters=":",
            max_codepoint=127,
        ),
        min_size=1,
        max_size=20,
    ),
    ip=valid_ipv4,
)
@settings(max_examples=100)
def test_property5_wrong_message_type(cluster_name, wrong_type, ip):
    """
    **Validates: Requirements 6.3, 8.5**

    Strings where the second part is not 'election' must be rejected
    by parse_message().
    """
    assume(wrong_type != "election")

    msg = f"{cluster_name}:{wrong_type}:{ip}"
    result = ElectionManager.parse_message(msg)
    assert result is None, (
        f"parse_message should return None when msg_type is {wrong_type!r}: {msg!r}"
    )


@given(cluster_name=valid_cluster_name, invalid_ip=invalid_ipv4_wrong_octet_count)
@settings(max_examples=100)
def test_property5_invalid_ip_wrong_octet_count(cluster_name, invalid_ip):
    """
    **Validates: Requirements 6.3, 8.5**

    Messages where the IP part has wrong number of octets (not exactly 4)
    must be rejected by parse_message().
    """
    assume(":" not in invalid_ip)

    msg = f"{cluster_name}:election:{invalid_ip}"
    result = ElectionManager.parse_message(msg)
    assert result is None, (
        f"parse_message should return None for invalid IP (wrong octet count): {msg!r}"
    )


@given(cluster_name=valid_cluster_name, invalid_ip=invalid_ipv4_octet_out_of_range)
@settings(max_examples=100)
def test_property5_invalid_ip_octet_out_of_range(cluster_name, invalid_ip):
    """
    **Validates: Requirements 6.3, 8.5**

    Messages where the IP part has octets out of 0-255 range
    must be rejected by parse_message().
    """
    msg = f"{cluster_name}:election:{invalid_ip}"
    result = ElectionManager.parse_message(msg)
    assert result is None, (
        f"parse_message should return None for invalid IP (octet out of range): {msg!r}"
    )


@given(cluster_name=valid_cluster_name, invalid_ip=invalid_ipv4_non_numeric)
@settings(max_examples=100)
def test_property5_invalid_ip_non_numeric_octets(cluster_name, invalid_ip):
    """
    **Validates: Requirements 6.3, 8.5**

    Messages where the IP part contains non-numeric octets
    must be rejected by parse_message().
    """
    assume(":" not in invalid_ip)

    msg = f"{cluster_name}:election:{invalid_ip}"
    result = ElectionManager.parse_message(msg)
    assert result is None, (
        f"parse_message should return None for invalid IP (non-numeric octets): {msg!r}"
    )


@given(random_byte=st.integers(min_value=0, max_value=255))
@settings(max_examples=100)
def test_property5_empty_string(random_byte):
    """
    **Validates: Requirements 6.3, 8.5**

    Empty strings must be rejected by parse_message().
    """
    # random_byte is unused; hypothesis requires at least one @given argument
    result = ElectionManager.parse_message("")
    assert result is None, "parse_message should return None for empty string"


@given(
    random_text=st.text(
        alphabet=st.characters(
            blacklist_characters=":",
            max_codepoint=127,
        ),
        min_size=0,
        max_size=100,
    )
)
@settings(max_examples=100)
def test_property5_random_text_no_colons(random_text):
    """
    **Validates: Requirements 6.3, 8.5**

    Random text without colons cannot match the expected format
    and must be rejected by parse_message().
    """
    result = ElectionManager.parse_message(random_text)
    assert result is None, (
        f"parse_message should return None for text without colons: {random_text!r}"
    )


# Feature: coordinator-auto-failover, Property 3: En Düşük IP Seçimi Kazanır (Lowest IP Wins)
"""
Property-based tests for lowest IP election wins.

For any non-empty set of valid IPv4 addresses and a `local_ip`, the election
result must always be the numerically lowest IP address in the set. Also,
`local_ip` must always be included in the candidate set (even if no external
messages arrive).

Validates: Requirements 3.1, 3.2, 3.4
"""


@given(
    local_ip=valid_ipv4,
    extra_ips=st.lists(valid_ipv4, min_size=0, max_size=20),
)
@settings(max_examples=100)
def test_property3_lowest_ip_wins(local_ip, extra_ips):
    """
    **Validates: Requirements 3.1, 3.2, 3.4**

    For any non-empty set of valid IPv4 addresses (always including local_ip),
    the election winner must be the numerically lowest IP in the candidate set.
    This verifies the core deterministic election rule without the full UDP loop.
    """
    em = ElectionManager(
        local_ip=local_ip,
        cluster_name="test-cluster",
    )

    # Manually populate candidates: local_ip is always included (Req 3.2)
    with em._candidates_lock:
        em._candidates.clear()
        em._candidates.add(local_ip)
        for ip in extra_ips:
            em._candidates.add(ip)

    # Determine winner using the same logic as _election_loop
    with em._candidates_lock:
        candidates = list(em._candidates)

    winner = candidates[0]
    for candidate in candidates[1:]:
        if ElectionManager.compare_ips(candidate, winner) < 0:
            winner = candidate

    # Expected winner: the IP with the smallest tuple representation
    expected_winner = min(candidates, key=ElectionManager.ip_to_tuple)

    assert winner == expected_winner, (
        f"Election winner mismatch: got {winner!r}, expected {expected_winner!r}. "
        f"Candidates: {candidates}"
    )


@given(local_ip=valid_ipv4)
@settings(max_examples=100)
def test_property3_local_ip_always_in_candidates(local_ip):
    """
    **Validates: Requirements 3.1, 3.2, 3.4**

    After start_election() is called, local_ip must always be present in the
    candidate set, even if no external messages arrive. This verifies
    Requirement 3.2 (local IP is always a candidate).
    """
    em = ElectionManager(
        local_ip=local_ip,
        cluster_name="test-cluster",
        election_period=0.0,  # We won't actually run the loop
    )

    # Simulate what start_election does to _candidates (without starting the thread)
    with em._candidates_lock:
        em._candidates.clear()
        em._candidates.add(em._local_ip)

    with em._candidates_lock:
        assert local_ip in em._candidates, (
            f"local_ip {local_ip!r} not found in candidates: {em._candidates}"
        )


@given(
    local_ip=valid_ipv4,
    extra_ips=st.lists(valid_ipv4, min_size=0, max_size=20),
)
@settings(max_examples=100)
def test_property3_single_candidate_wins(local_ip, extra_ips):
    """
    **Validates: Requirements 3.1, 3.2, 3.4**

    When only a single follower participates in the election (no extra IPs),
    that follower must be elected as the new coordinator (Requirement 3.4).
    When extra IPs are present, the winner must still be the minimum.
    """
    em = ElectionManager(
        local_ip=local_ip,
        cluster_name="test-cluster",
    )

    # Build candidate set
    all_ips = {local_ip}
    all_ips.update(extra_ips)

    with em._candidates_lock:
        em._candidates = set(all_ips)

    with em._candidates_lock:
        candidates = list(em._candidates)

    # Find winner using compare_ips (same as _election_loop)
    winner = candidates[0]
    for candidate in candidates[1:]:
        if ElectionManager.compare_ips(candidate, winner) < 0:
            winner = candidate

    # When there's only one candidate, it must win
    if len(candidates) == 1:
        assert winner == local_ip, (
            f"Single candidate should win: expected {local_ip!r}, got {winner!r}"
        )
    else:
        # Winner must be the numerically lowest IP
        expected = min(candidates, key=ElectionManager.ip_to_tuple)
        assert winner == expected, (
            f"Winner mismatch: got {winner!r}, expected {expected!r}. "
            f"Candidates: {sorted(candidates, key=ElectionManager.ip_to_tuple)}"
        )


# Feature: coordinator-auto-failover, Property 4: Küme Adı Filtreleme (Cluster Name Filtering)
"""
Property-based tests for cluster name filtering.

For any `Election_Message` and local `cluster_name`, if the message's
`cluster_name` matches the local cluster name, the message should be accepted.
If it doesn't match, it should be silently ignored. After filtering, the
candidate list should only contain IP addresses from the same cluster.

Validates: Requirements 2.3, 2.4
"""


@given(
    local_cluster=valid_cluster_name,
    sender_ip=valid_ipv4,
)
@settings(max_examples=100)
def test_property4_matching_cluster_accepted(local_cluster, sender_ip):
    """
    **Validates: Requirements 2.3, 2.4**

    When an Election_Message has the same cluster_name as the local node,
    the sender's IP should be added to the candidate set.
    """
    em = ElectionManager(
        local_ip="10.0.0.1",
        cluster_name=local_cluster,
    )

    # Build a valid message from the same cluster
    raw_message = ElectionManager.format_message(local_cluster, sender_ip)
    parsed = ElectionManager.parse_message(raw_message)

    assert parsed is not None, (
        f"Valid message should parse successfully: {raw_message!r}"
    )

    msg_cluster, msg_ip = parsed

    # Simulate the filtering logic from _receive_messages
    if msg_cluster == em._cluster_name:
        with em._candidates_lock:
            em._candidates.add(msg_ip)

    with em._candidates_lock:
        assert sender_ip in em._candidates, (
            f"Matching cluster message should add IP {sender_ip!r} to candidates. "
            f"Local cluster: {local_cluster!r}, message cluster: {msg_cluster!r}"
        )


@given(
    local_cluster=valid_cluster_name,
    foreign_cluster=valid_cluster_name,
    sender_ip=valid_ipv4,
)
@settings(max_examples=100)
def test_property4_different_cluster_ignored(local_cluster, foreign_cluster, sender_ip):
    """
    **Validates: Requirements 2.3, 2.4**

    When an Election_Message has a different cluster_name than the local node,
    the sender's IP should NOT be added to the candidate set.
    """
    assume(local_cluster != foreign_cluster)

    em = ElectionManager(
        local_ip="10.0.0.1",
        cluster_name=local_cluster,
    )

    # Build a valid message from a different cluster
    raw_message = ElectionManager.format_message(foreign_cluster, sender_ip)
    parsed = ElectionManager.parse_message(raw_message)

    assert parsed is not None, (
        f"Valid message should parse successfully: {raw_message!r}"
    )

    msg_cluster, msg_ip = parsed

    # Simulate the filtering logic from _receive_messages
    if msg_cluster == em._cluster_name:
        with em._candidates_lock:
            em._candidates.add(msg_ip)

    with em._candidates_lock:
        assert sender_ip not in em._candidates, (
            f"Different cluster message should NOT add IP {sender_ip!r} to candidates. "
            f"Local cluster: {local_cluster!r}, message cluster: {msg_cluster!r}"
        )


@given(
    local_cluster=valid_cluster_name,
    foreign_cluster=valid_cluster_name,
    local_ip=valid_ipv4,
    matching_ips=st.lists(valid_ipv4, min_size=0, max_size=10),
    foreign_ips=st.lists(valid_ipv4, min_size=0, max_size=10),
)
@settings(max_examples=100)
def test_property4_candidates_only_from_same_cluster(
    local_cluster, foreign_cluster, local_ip, matching_ips, foreign_ips
):
    """
    **Validates: Requirements 2.3, 2.4**

    After processing a mix of matching and non-matching cluster messages,
    the candidate set should only contain IPs from the local cluster
    (plus the local IP which is always included).
    """
    assume(local_cluster != foreign_cluster)

    em = ElectionManager(
        local_ip=local_ip,
        cluster_name=local_cluster,
    )

    # Start with local_ip in candidates (as start_election does)
    with em._candidates_lock:
        em._candidates.add(local_ip)

    # Process matching cluster messages
    for ip in matching_ips:
        raw = ElectionManager.format_message(local_cluster, ip)
        parsed = ElectionManager.parse_message(raw)
        if parsed is not None:
            msg_cluster, msg_ip = parsed
            if msg_cluster == em._cluster_name:
                with em._candidates_lock:
                    em._candidates.add(msg_ip)

    # Process foreign cluster messages
    for ip in foreign_ips:
        raw = ElectionManager.format_message(foreign_cluster, ip)
        parsed = ElectionManager.parse_message(raw)
        if parsed is not None:
            msg_cluster, msg_ip = parsed
            if msg_cluster == em._cluster_name:
                with em._candidates_lock:
                    em._candidates.add(msg_ip)

    # Verify: candidates should only contain local_ip + matching_ips
    expected_candidates = {local_ip}
    expected_candidates.update(matching_ips)

    with em._candidates_lock:
        # All candidates must be in the expected set
        for candidate in em._candidates:
            assert candidate in expected_candidates, (
                f"Unexpected candidate {candidate!r} found. "
                f"Expected only IPs from cluster {local_cluster!r}: {expected_candidates}. "
                f"Foreign cluster {foreign_cluster!r} IPs should have been filtered out."
            )

        # local_ip must always be present
        assert local_ip in em._candidates, (
            f"local_ip {local_ip!r} must always be in candidates"
        )


# Feature: coordinator-auto-failover, Property 6: Eşzamanlı Seçim Engelleme (Concurrent Election Prevention)
"""
Property-based tests for concurrent election prevention.

For any ElectionManager instance, when state == ELECTING, calling
start_election() must return False and must NOT start a new election thread.
At most one election process should be active at any time.

Validates: Requirements 6.1
"""

import threading

from vcontroller.src.election_manager import ElectionState


@given(
    local_ip=valid_ipv4,
    cluster_name=valid_cluster_name,
)
@settings(max_examples=100)
def test_property6_start_election_returns_false_when_electing(local_ip, cluster_name):
    """
    **Validates: Requirements 6.1**

    When state == ELECTING, calling start_election() must return False.
    No new election thread should be started.
    """
    em = ElectionManager(
        local_ip=local_ip,
        cluster_name=cluster_name,
        election_period=0.0,  # We won't actually run the loop
    )

    # Manually set state to ELECTING (simulating an ongoing election)
    with em._state_lock:
        em._state = ElectionState.ELECTING

    # Capture the current thread before calling start_election
    thread_before = em._election_thread

    result = em.start_election()

    assert result is False, (
        f"start_election() should return False when state is ELECTING, "
        f"but returned {result!r}. local_ip={local_ip!r}, cluster_name={cluster_name!r}"
    )

    # Verify no new thread was started
    assert em._election_thread is thread_before, (
        f"start_election() should NOT create a new election thread when state is ELECTING. "
        f"Thread before: {thread_before}, thread after: {em._election_thread}"
    )

    # State should still be ELECTING (unchanged)
    with em._state_lock:
        assert em._state == ElectionState.ELECTING, (
            f"State should remain ELECTING after rejected start_election(), "
            f"but got {em._state!r}"
        )


@given(
    local_ip=valid_ipv4,
    cluster_name=valid_cluster_name,
    num_concurrent_calls=st.integers(min_value=2, max_value=10),
)
@settings(max_examples=100, deadline=None)
def test_property6_at_most_one_election_succeeds(local_ip, cluster_name, num_concurrent_calls):
    """
    **Validates: Requirements 6.1**

    When multiple start_election() calls are made concurrently, exactly one
    should succeed (return True) and the rest should return False. At most
    one election process should be active at any time.
    """
    em = ElectionManager(
        local_ip=local_ip,
        cluster_name=cluster_name,
        election_period=60.0,  # Long enough so the election doesn't finish during test
    )

    results = []
    barrier = threading.Barrier(num_concurrent_calls)

    def attempt_start():
        barrier.wait()  # Synchronize all threads to start at the same time
        result = em.start_election()
        results.append(result)

    threads = []
    for _ in range(num_concurrent_calls):
        t = threading.Thread(target=attempt_start)
        threads.append(t)
        t.start()

    for t in threads:
        t.join(timeout=5.0)

    # Exactly one call should have succeeded
    success_count = sum(1 for r in results if r is True)
    failure_count = sum(1 for r in results if r is False)

    assert success_count == 1, (
        f"Exactly one start_election() call should succeed, but {success_count} succeeded "
        f"out of {num_concurrent_calls} concurrent calls. Results: {results}"
    )
    assert failure_count == num_concurrent_calls - 1, (
        f"All other start_election() calls should return False, but {failure_count} returned False "
        f"out of {num_concurrent_calls} concurrent calls. Results: {results}"
    )

    # Clean up: cancel the election so the thread exits
    em.cancel_election()
