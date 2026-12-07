from decimal import Decimal

import pytest

import compare_recommendations as r

T0 = 1_700_000_000.0  # 2023-11-14T22:13:20Z


def iso(seconds_after_t0):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(T0 + seconds_after_t0, timezone.utc).isoformat().replace("+00:00", "Z")


def vpa_row(seconds, obj, cpu="100m", memory="100Mi", namespace="ns", container="c"):
    row = {"query_start": iso(seconds), "namespace": namespace, "vpa": obj, "container": container}
    row.update({field: cpu if field.endswith("cpu") else memory for field in r.FIELDS})
    return row


def recommendation(cpu="0.1", memory="104857600"):
    return tuple(Decimal(cpu) if field.endswith("cpu") else Decimal(memory) for field in r.FIELDS)


@pytest.mark.parametrize("text, expected", [
    ("25m", Decimal("0.025")),
    ("250Mi", Decimal(250 * 2**20)),
    ("2Gi", Decimal(2 * 2**30)),
    ("1k", Decimal(1000)),
    ("511772986", Decimal(511772986)),
    ("", None),
])
def test_parse_quantity(text, expected):
    assert r.parse_quantity(text) == expected


def test_to_seconds_cuts_nanoseconds():
    assert r.to_seconds("2023-11-14T22:13:20.123456789Z") == pytest.approx(T0 + 0.123456)


def test_build_sequences_keeps_only_changes():
    rows = [vpa_row(0, "dep"), vpa_row(10, "dep"), vpa_row(20, "dep", cpu="200m")]
    assert [elapsed for elapsed, _ in r.build_sequences(rows, T0)[("ns", "dep", "c")]] == [0, 20]


def test_build_sequences_treats_notations_of_one_value_as_equal():
    rows = [vpa_row(0, "dep", cpu="1000m"), vpa_row(10, "dep", cpu="1")]
    assert len(r.build_sequences(rows, T0)[("ns", "dep", "c")]) == 1


def test_build_sequences_drops_rows_after_the_horizon():
    rows = [vpa_row(0, "dep"), vpa_row(100, "dep", cpu="200m")]
    assert len(r.build_sequences(rows, T0, horizon_s=50)[("ns", "dep", "c")]) == 1


def test_pair_keys_matches_object_with_its_b_object():
    sequences = {("ns", "dep", "c"): [], ("ns", "dep--b", "c"): []}
    assert r.pair_keys(sequences) == [(("ns", "dep", "c"), ("ns", "dep--b", "c"))]


def test_pair_keys_skips_objects_without_b():
    assert r.pair_keys({("ns", "dep", "c"): []}) == []


def test_pair_keys_keeps_only_listed_workloads():
    sequences = {("ns", "a", "c"): [], ("ns", "a--b", "c"): [], ("ns", "b", "c"): [], ("ns", "b--b", "c"): []}
    assert [pair[0][1] for pair in r.pair_keys(sequences, {"ns/b"})] == ["b"]


def test_positional_differences_counts_differing_positions():
    assert r.positional_differences([1, 2, 3], [1, 9, 3]) == 1


def test_positional_differences_counts_each_extra_recommendation():
    assert r.positional_differences([1, 2], [1, 2, 3, 4]) == 2


def pair_of(sequence_a, sequence_b):
    return {("ns", "dep", "c"): sequence_a, ("ns", "dep--b", "c"): sequence_b}, [(("ns", "dep", "c"), ("ns", "dep--b", "c"))]


def test_compare_counts_values_of_the_longer_side():
    sequences, pairs = pair_of([(0, 1), (5, 2)], [(0, 1)])
    assert r.compare(sequences, pairs).values == 2


def test_compare_equal_percent():
    sequences, pairs = pair_of([(0, 1), (5, 2), (9, 3), (12, 4)], [(0, 1), (5, 2), (9, 3), (12, 5)])
    assert r.compare(sequences, pairs).equal_percent == 75


def test_compare_counts_identical_pairs():
    sequences, pairs = pair_of([(0, 1)], [(3, 1)])
    assert r.compare(sequences, pairs).identical_pairs == 1

