"""SPEC-005 FR-1 and FR-2 (AC-1, AC-2): duplicate-pair candidates and CV-job pairs."""

import dataclasses

from odyssean.evals.sampling.duplicates import PairCandidate, PairRow, draw_duplicate_pairs

BODY = "we build ranking systems for search and we hire people to ship models weekly {}"


def _rows() -> list[PairRow]:
    rows: list[PairRow] = []
    for c in range(8):  # eight clusters of three near-identical copies
        for m in range(3):
            rows.append(
                PairRow(f"c{c}-m{m}", f"cl{c}", "src", f"co{c}", BODY.format(c) + " extra" * m, "h")
            )
    for c in range(8):  # per company, one different posting: close to, but not in, the cluster
        rows.append(
            PairRow(f"n{c}", f"solo{c}", "src", f"co{c}", BODY.format(c) + " but for data", "h")
        )
    return rows


def test_halves_and_no_system_values_in_output() -> None:
    """FR-1: half same-cluster, half near-miss; no cluster id or similarity in the output."""
    rows = _rows()
    cluster = {r.job_id: r.cluster_id for r in rows}
    draw = draw_duplicate_pairs(rows, size=8, seed=3)
    assert (draw.same_cluster, draw.near_miss) == (4, 4)
    assert len(draw.pairs) == 8
    same = sum(cluster[p.first_id] == cluster[p.second_id] for p in draw.pairs)
    assert same == 4
    assert len({frozenset((p.first_id, p.second_id)) for p in draw.pairs}) == 8
    assert {f.name for f in dataclasses.fields(PairCandidate)} == {
        "first_id",
        "second_id",
        "first_hash",
        "second_hash",
    }
    again = draw_duplicate_pairs(list(reversed(rows)), size=8, seed=3)
    assert draw.pairs == again.pairs
    assert draw.pairs != draw_duplicate_pairs(rows, size=8, seed=4).pairs


def test_shortfall_is_reported_not_padded() -> None:
    """FR-1: with no near-misses available the draw says so instead of inventing pairs."""
    rows = [r for r in _rows() if r.job_id.startswith("c")]
    draw = draw_duplicate_pairs(rows, size=8, seed=1)
    assert draw.near_miss == 0
    assert draw.same_cluster == 4
