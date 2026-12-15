"""FR-43, FR-44, T-63: the deterministic numeric checker. Every number must be tool-sourced under
the stated units and rounding policy; direction words must match the sign of a returned delta."""

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from analyst_helpers import PREV, WEEK, make_tools
from odyssean.agents.analyst.checker import check_draft
from odyssean.agents.analyst.draft import AnalystDraft, Claim, Paragraph
from odyssean.agents.analyst.ledger import Ledger, Quantity
from odyssean.agents.analyst.numbers import round_half_up
from odyssean.agents.analyst.tools import AnalystTools, CalcArgs, CompareArgs, GetMetricArgs


class Refs:
    """Reference ids a model would have seen: it ran the tools first."""

    def __init__(self) -> None:
        self.tools: AnalystTools = make_tools()
        opened = self.tools.get_metric(GetMetricArgs(week=WEEK, metric="open_roles"))
        share = self.tools.get_metric(
            GetMetricArgs(
                week=WEEK, metric="breakdown_cell", dimension="role_family", key="ml_engineer"
            )
        )
        pay = self.tools.get_metric(
            GetMetricArgs(week=WEEK, metric="salary_median", dimension="group", key="combined")
        )
        change = self.tools.compare_weeks(
            CompareArgs(from_week=PREV, to_week=WEEK, metric="open_roles")
        )
        share_change = self.tools.compare_weeks(
            CompareArgs(
                from_week=PREV,
                to_week=WEEK,
                metric="breakdown_cell",
                dimension="role_family",
                key="ml_engineer",
            )
        )
        assert opened.cell
        assert share.cell
        assert pay.cell
        assert change.ref
        assert share_change.ref
        self.opened, self.share, self.pay = opened.cell.ref, share.cell.ref, pay.cell.ref
        self.change, self.share_change = change.ref, share_change.ref

    @property
    def ledger(self) -> Ledger:
        return self.tools.ledger


def draft(*claims: tuple[str, list[str]]) -> AnalystDraft:
    return AnalystDraft(
        week=WEEK,
        paragraphs=[Paragraph(claims=[Claim(text=t, refs=r) for t, r in claims])],
    )


def codes(refs: Refs, *claims: tuple[str, list[str]]) -> list[str]:
    return [v.code for v in check_draft(draft(*claims), refs.ledger).violations]


def test_wrong_rounded_invented_direction() -> None:
    """FR-43 / AC-44: wrong, mis-rounded, invented, wrong-direction fail; a correct draft passes."""
    r = Refs()
    good = draft(
        (f"Open roles in {WEEK} were 460, up 15% on {PREV}.", [r.opened, r.change]),
        ("ML engineers were 12.3% of postings, about 12%.", [r.share]),
        ("The median salary was £62,345, roughly £62k.", [r.pay]),
        ("The ML engineer share rose by 2.3 percentage points.", [r.share_change]),
    )
    report = check_draft(good, r.ledger)
    assert report.passed, report.violations
    assert report.numbers_checked == 7
    assert codes(r, ("Open roles were 470.", [r.opened])) == ["not_tool_sourced"]
    assert codes(r, ("ML engineers were 13% of postings.", [r.share])) == ["not_tool_sourced"]
    assert codes(r, ("Open roles rose 20%.", [r.opened, r.change])) == ["not_tool_sourced"]
    assert codes(r, ("Open roles fell 15%.", [r.opened, r.change])) == ["direction_mismatch"]


def test_number_without_citation_fails() -> None:
    """FR-43: a number that is in the ledger but not cited by its claim still fails."""
    r = Refs()
    assert codes(r, ("Open roles were 460.", [])) == ["uncited"]
    assert codes(r, ("The median salary was £62,345.", [r.opened])) == ["uncited"]
    assert codes(r, ("Open roles were 460.", ["r_deadbeef"])) == ["unknown_ref", "uncited"]


def test_units_and_rounding_policy() -> None:
    """FR-43: %, counts, GBP and pp each match only their own unit, at the claim's decimals."""
    r = Refs()
    ok = [
        ("Open roles were 460.", [r.opened]),
        ("Open roles were 460 roles.", [r.opened]),
        ("A 12% share.", [r.share]),
        ("A 12.3% share.", [r.share]),
        ("A 12.34% share.", [r.share]),
        ("Pay was £62k.", [r.pay]),
        ("Pay was £62.3k.", [r.pay]),
        ("Pay was £62,345.", [r.pay]),
        ("Pay moved by 2.3 pp.", [r.share_change]),
        ("The count was 56.", [r.share]),
    ]
    for claim in ok:
        assert codes(r, claim) == [], claim
    bad = [
        ("A 12.4% share.", [r.share]),  # wrong at the stated precision
        ("A 0.12% share.", [r.share]),  # a fraction passed off as a percent
        ("Pay was 62345.", [r.pay]),  # pounds need the sign
        ("Pay was £63k.", [r.pay]),  # 62.345 rounds to 62
        ("Open roles were 460%.", [r.opened]),  # a count is not a percent
        ("Open roles were £460.", [r.opened]),
        ("The share was 56%.", [r.share]),
    ]
    for claim in bad:
        assert codes(r, claim) == ["not_tool_sourced"], claim


def test_rounding_is_half_up() -> None:
    """FR-43: 12.5 rounds to 13 and 12.345 to 12.35; never banker's rounding or float noise."""
    ledger = Ledger()
    ledger.register("r_half", {"v": Quantity(Decimal("0.125"), "share")})
    ledger.register("r_fine", {"v": Quantity(Decimal("0.12345"), "share")})
    assert check_draft(draft(("A 12.35% share.", ["r_fine"])), ledger).passed
    report = check_draft(draft(("A 13% share.", ["r_half"])), ledger)
    assert report.passed
    assert not check_draft(draft(("A 12% share.", ["r_half"])), ledger).passed


def test_direction_words_need_a_matching_delta() -> None:
    """FR-43: direction words check the sign of a cited difference; flat needs a zero change."""
    r = Refs()
    assert codes(r, ("Roles rose.", [r.change])) == []
    assert codes(r, ("Roles are higher.", [r.change])) == []
    assert codes(r, ("Roles are down.", [r.change])) == ["direction_mismatch"]
    assert codes(r, ("Roles fell.", [r.change])) == ["direction_mismatch"]
    assert codes(r, ("Roles were flat.", [r.change])) == ["direction_mismatch"]
    assert codes(r, ("Roles rose.", [r.opened])) == ["direction_unsupported"]
    assert codes(r, ("Roles rose.", [])) == ["direction_unsupported"]
    assert codes(r, ("Roles rose while pay fell.", [r.change])) == ["mixed_directions"]
    assert codes(r, ("Up to ten teams.", [])) != ["direction_unsupported"]


def test_explicit_signs_must_match() -> None:
    """FR-43: a written sign must agree with the sign of the returned difference."""
    r = Refs()
    assert codes(r, ("Roles changed by +15%.", [r.change])) == []
    assert codes(r, ("Roles changed by -15%.", [r.change])) == ["not_tool_sourced"]


def test_week_ids_dates_and_alphanumeric_names_are_not_numbers() -> None:
    """FR-43: week ids, ISO dates and names such as k8s are labels, not figures."""
    r = Refs()
    text = f"Between {PREV} and {WEEK} (2026-12-07), k8s and Neo4j demand grew."
    assert codes(r, (text, [r.change])) == []
    assert codes(r, ("In the 2nd quarter.", [])) == []


def test_number_words_are_checked() -> None:
    """FR-43: spelled-out quantities cannot dodge the checker."""
    r = Refs()
    assert codes(r, ("Roles doubled to six hundred.", [r.opened])) == ["not_tool_sourced"]
    assert codes(r, ("There were three hundred roles.", [r.opened])) == ["not_tool_sourced"]


def test_calc_results_are_tool_sourced() -> None:
    """FR-43: a number the model computed itself fails; the same number from calc passes."""
    r = Refs()
    ratio = f"{r.opened}.n / {r.share}.n"
    mine = "Roughly 8.2 roles per ML engineer role."
    assert codes(r, (mine, [r.opened, r.share])) == ["not_tool_sourced"]
    result = r.tools.calc(CalcArgs(expression=ratio, unit="number"))
    assert result.ok
    assert result.ref
    assert codes(r, (mine, [result.ref])) == []
    assert codes(r, ("Roughly 8.3 roles per ML engineer role.", [result.ref])) == [
        "not_tool_sourced"
    ]


@pytest.mark.parametrize("bad", ["", " "])
def test_draft_schema_rejects_empty_claims(bad: str) -> None:
    """FR-43: a claim has text and a bounded list of well-formed reference ids."""
    with pytest.raises(ValueError):  # noqa: PT011
        Claim(text=bad, refs=[])
    with pytest.raises(ValueError):  # noqa: PT011
        Claim(text="ok", refs=["not a ref"])


@given(
    share=st.integers(min_value=1, max_value=9999), decimals=st.integers(min_value=0, max_value=2)
)
def test_property_rounded_percent_passes_and_neighbour_fails(share: int, decimals: int) -> None:
    """FR-43: any share's half-up percent at the shown decimals passes; its neighbour fails."""
    value = Decimal(share) / Decimal(10000)
    ledger = Ledger()
    ledger.register("r_prop", {"v": Quantity(value, "share")})
    exact = round_half_up(value * 100, decimals)
    step = Decimal(1).scaleb(-decimals)
    shown = f"{exact:.{decimals}f}"
    neighbour = f"{exact + step:.{decimals}f}"
    assert check_draft(draft((f"A {shown}% share.", ["r_prop"])), ledger).passed
    assert not check_draft(draft((f"A {neighbour}% share.", ["r_prop"])), ledger).passed


def test_suppressed_cell_rejected() -> None:
    """FR-44 / AC-45: citing a suppressed cell, or stating a figure beside its label, fails."""
    r = Refs()
    hidden = r.tools.get_metric(
        GetMetricArgs(
            week=WEEK, metric="breakdown_cell", dimension="role_family", key="quant_researcher"
        )
    )
    assert hidden.cell is not None
    assert hidden.cell.suppressed
    assert codes(r, ("Quant researchers were common.", [hidden.cell.ref])) == ["suppressed_ref"]
    # Even a true figure beside the label fails: the checker never learns the hidden value.
    assert codes(r, ("Quant researcher roles were 5% of postings.", [r.share])) == [
        "not_tool_sourced",
        "suppressed_label",
    ]
    # The label with no number is not a figure; a visible cell's figure is unaffected.
    assert codes(r, ("Quant researcher figures are withheld this week.", [])) == []
    assert codes(r, ("ML engineers were 12% of postings.", [r.share])) == []


def test_comparison_with_a_suppressed_side_gives_nothing_to_cite() -> None:
    """FR-44: a delta touching a suppressed week cannot be cited; it has no figures."""
    r = Refs()
    pair = r.tools.compare_weeks(
        CompareArgs(
            from_week=PREV,
            to_week=WEEK,
            metric="breakdown_cell",
            dimension="role_family",
            key="quant_researcher",
        )
    )
    assert pair.suppressed
    assert pair.ref is not None
    assert codes(r, ("Quant researchers fell 4 points.", [pair.ref])) == [
        "suppressed_ref",
        "not_tool_sourced",
        "direction_unsupported",
        "suppressed_label",
    ]
