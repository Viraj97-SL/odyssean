"""Global one-to-one field-to-key assignment with a margin rule (FR-11, A30).

Greedy matching lets an early field steal the key a later, better-matching field needs. Here the
whole form is solved at once (Kuhn-Munkres, maximising total score; no scipy). Then every chosen
pair is stress-tested: if forbidding it costs no more than `margin` in total score, the pair is a
tie (two keys for one field, or two fields for one key) and the field becomes `unmapped`, never
best-guessed. The result never uses a profile key twice.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

DEFAULT_MIN_SCORE: Final = 0.5
DEFAULT_MARGIN: Final = 0.1
REASON_NO_RULE: Final = "no_rule"
REASON_AMBIGUOUS: Final = "ambiguous"
REASON_LOST: Final = "lost_to_better_match"
_EPSILON: Final = 1e-9
_FORBIDDEN: Final = -1.0  # below any real score, so a forbidden pair is never worth taking

Scores = Mapping[str, Mapping[str, float]]  # field_id -> profile key -> score in [0, 1]


@dataclass(frozen=True)
class Mapped:
    """The outcome for one field: a key and its score, or unmapped with a reason."""

    field_id: str
    key: str | None
    score: float | None
    reason: str | None = None


def _hungarian_min(cost: Sequence[Sequence[float]]) -> list[int]:
    """Min-cost assignment of every row to a distinct column (rows <= columns)."""
    rows, cols = len(cost), len(cost[0])
    inf = float("inf")
    u, v = [0.0] * (rows + 1), [0.0] * (cols + 1)
    match, way = [0] * (cols + 1), [0] * (cols + 1)  # match[j]: row (1-based) holding column j
    for i in range(1, rows + 1):
        match[0], j0 = i, 0
        minv, used = [inf] * (cols + 1), [False] * (cols + 1)
        while True:
            used[j0] = True
            i0, delta, j1 = match[j0], inf, 0
            for j in range(1, cols + 1):
                if used[j]:
                    continue
                current = cost[i0 - 1][j - 1] - u[i0] - v[j]
                if current < minv[j]:
                    minv[j], way[j] = current, j0
                if minv[j] < delta:
                    delta, j1 = minv[j], j
            for j in range(cols + 1):
                if used[j]:
                    u[match[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if match[j0] == 0:
                break
        while j0:
            j1 = way[j0]
            match[j0] = match[j1]
            j0 = j1
    result = [0] * rows
    for j in range(1, cols + 1):
        if match[j]:
            result[match[j] - 1] = j - 1
    return result


def optimal_assignment(matrix: Sequence[Sequence[float]]) -> list[int | None]:
    """Row-to-column assignment maximising total score; unassigned rows get None."""
    if not matrix or not matrix[0]:
        return [None] * len(matrix)
    rows, cols = len(matrix), len(matrix[0])
    if rows <= cols:
        return list(_hungarian_min([[-s for s in row] for row in matrix]))
    transposed = [[-matrix[r][c] for r in range(rows)] for c in range(cols)]
    by_column = _hungarian_min(transposed)
    result: list[int | None] = [None] * rows
    for col, row in enumerate(by_column):
        result[row] = col
    return result


def _total(matrix: Sequence[Sequence[float]]) -> tuple[float, list[int | None]]:
    chosen = optimal_assignment(matrix)
    total = sum(matrix[r][c] for r, c in enumerate(chosen) if c is not None and matrix[r][c] > 0)
    return total, chosen


def _matrix(
    scores: Scores, fields: list[str], keys: list[str], min_score: float
) -> list[list[float]]:
    return [[s if (s := scores[f].get(k, 0.0)) >= min_score else 0.0 for k in keys] for f in fields]


def _is_tie(matrix: list[list[float]], row: int, col: int, best: float, margin: float) -> bool:
    """True when forbidding (row, col) loses at most `margin` of the total score."""
    forbidden = [list(r) for r in matrix]
    forbidden[row][col] = _FORBIDDEN
    alternative, _ = _total(forbidden)
    return best - alternative <= margin + _EPSILON


def _has_rivals(matrix: list[list[float]], row: int, col: int) -> bool:
    other_keys = any(s > 0 for c, s in enumerate(matrix[row]) if c != col)
    other_fields = any(matrix[r][col] > 0 for r in range(len(matrix)) if r != row)
    return other_keys or other_fields


def _unassigned_reason(
    matrix: list[list[float]], row: int, holders: dict[int, int], ambiguous: set[int]
) -> str:
    """Why a field with no key has none: no rule, a tie with the key's holder, or a clear loss."""
    candidates = [c for c, s in enumerate(matrix[row]) if s > 0]
    if not candidates:
        return REASON_NO_RULE
    if any(holders.get(c) in ambiguous for c in candidates):
        return REASON_AMBIGUOUS
    return REASON_LOST


def assign(
    scores: Scores, *, min_score: float = DEFAULT_MIN_SCORE, margin: float = DEFAULT_MARGIN
) -> dict[str, Mapped]:
    """Map fields to profile keys one-to-one; ties and weak matches become `unmapped`."""
    fields = list(scores)
    keys = sorted({k for per_field in scores.values() for k in per_field})
    matrix = _matrix(scores, fields, keys, min_score)
    best, chosen = _total(matrix) if keys else (0.0, [None] * len(fields))
    holders = {c: r for r, c in enumerate(chosen) if c is not None and matrix[r][c] > 0}
    ambiguous = {
        r
        for c, r in holders.items()
        if _has_rivals(matrix, r, c) and _is_tie(matrix, r, c, best, margin)
    }
    result: dict[str, Mapped] = {}
    for row, field_id in enumerate(fields):
        col = chosen[row]
        if row in ambiguous:
            result[field_id] = Mapped(field_id, None, None, REASON_AMBIGUOUS)
        elif col is None or row not in holders.values():
            reason = _unassigned_reason(matrix, row, holders, ambiguous)
            result[field_id] = Mapped(field_id, None, None, reason)
        else:
            result[field_id] = Mapped(field_id, keys[col], matrix[row][col])
    return result
