"""FR-23 (AC-23): salary extraction, structured fields first, text patterns second."""

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from odyssean.config.settings import SalarySettings, Settings
from odyssean.domain.job import SalaryPeriod, SalarySource
from odyssean.enrich.salary import ExtractedSalary, extract_salary
from odyssean.enrich.salary_annual import AnnualSalary, annualise_salary

D = Decimal
Y, DAY, HOUR, MONTH = SalaryPeriod.YEAR, SalaryPeriod.DAY, SalaryPeriod.HOUR, SalaryPeriod.MONTH
TEXT, STRUCT, NONE = SalarySource.TEXT, SalarySource.STRUCTURED, SalarySource.NONE


def _text(text: str) -> ExtractedSalary:
    return extract_salary(text=text)


@pytest.mark.parametrize(
    ("text", "low", "high", "currency", "period"),
    [
        ("GBP 400-500 per day", D(400), D(500), "GBP", DAY),
        ("50-60k", D(50000), D(60000), None, Y),
        ("30 per hour", D(30), D(30), None, HOUR),
        ("£50,000 - £60,000 per annum", D(50000), D(60000), "GBP", Y),
        ("Salary: £55k-£65k", D(55000), D(65000), "GBP", Y),
        ("£50k to £60k DOE", D(50000), D(60000), "GBP", Y),
        ("between £50,000 and £60,000", D(50000), D(60000), "GBP", Y),
        ("£70,000", D(70000), D(70000), "GBP", Y),
        ("Up to £70k", None, D(70000), "GBP", Y),
        ("up to £600 per day", None, D(600), "GBP", DAY),
        ("From £45,000", D(45000), None, "GBP", Y),
        ("£55k+", D(55000), None, "GBP", Y),
        ("£600 per day inside IR35", D(600), D(600), "GBP", DAY),
        ("Day rate: £500-£600", D(500), D(600), "GBP", DAY),
        ("£40/hr", D(40), D(40), "GBP", HOUR),
        ("£25.50 per hour", D("25.50"), D("25.50"), "GBP", HOUR),
        ("£4,000 per month", D(4000), D(4000), "GBP", MONTH),
        ("€60,000", D(60000), D(60000), "EUR", Y),
        ("$120k-150k", D(120000), D(150000), "USD", Y),
        ("£50,000 plus bonus", D(50000), D(50000), "GBP", Y),
        ("£50k-£60k + 10% bonus and pension", D(50000), D(60000), "GBP", Y),
        ("Competitive salary, great benefits. Then £65k basic.", D(65000), D(65000), "GBP", Y),
    ],
)
def test_extraction_cases(
    text: str, low: Decimal | None, high: Decimal | None, currency: str | None, period: SalaryPeriod
) -> None:
    """AC-23: text patterns give min, max, currency, period and `salary_source=text`."""
    assert _text(text) == ExtractedSalary(low, high, currency, period, TEXT)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Competitive salary",
        "Great benefits and a flexible working policy",
        "5+ years of experience, 2-3 years with Python",
        "Founded in 2015-2016 era; 1,500 employees",
        "£1,500 sign-on bonus",
        "£500 learning budget per year",
        "Bonus of up to £5,000",
        "Office has a spa; works 3 days per month in the office",
        "£5 lunch voucher",
    ],
)
def test_no_pay_gives_source_none(text: str) -> None:
    """AC-23: postings without pay get `salary_source=none` and no values."""
    assert _text(text) == ExtractedSalary(None, None, None, None, NONE)


def test_structured_fields_win_over_text() -> None:
    """FR-23: structured values are used first and the text is not consulted for them."""
    result = extract_salary(
        salary_min=D(60000), salary_max=D(80000), currency="gbp", period_raw="YEAR", text="£1-£2"
    )
    assert result == ExtractedSalary(D(60000), D(80000), "GBP", Y, STRUCT)


@pytest.mark.parametrize(
    ("raw", "period"),
    [("year", Y), ("Yearly", Y), ("annual", Y), ("per annum", Y), ("DAY", DAY), ("daily", DAY),
     ("hour", HOUR), ("Hourly", HOUR), ("month", MONTH), ("monthly", MONTH)],
)  # fmt: skip
def test_structured_period_vocabulary(raw: str, period: SalaryPeriod) -> None:
    """FR-23: vendor period words map to the enum."""
    result = extract_salary(salary_min=D(10), salary_max=D(20), period_raw=raw)
    assert result.period == period


def test_structured_unknown_period_uses_text_cue_then_plausibility() -> None:
    """FR-23: a missing structured period is inferred from a cue in the text, else magnitude."""
    cued = extract_salary(salary_min=D(700), salary_max=D(800), text="Day rate, outside IR35")
    assert (cued.period, cued.source) == (DAY, STRUCT)
    big = extract_salary(salary_min=D(55000), salary_max=D(75000), text="Great team")
    assert big.period == Y
    small = extract_salary(salary_min=D(700), salary_max=D(800), text="Great team")
    assert small.period == SalaryPeriod.UNKNOWN


def test_structured_garbage_falls_back_to_text() -> None:
    """FR-23: zero or negative structured values are ignored (v0.x '£0k-£0k' lesson)."""
    result = extract_salary(salary_min=D(0), salary_max=D(0), text="£60,000 per year")
    assert result == ExtractedSalary(D(60000), D(60000), "GBP", Y, TEXT)
    assert extract_salary(salary_min=D(-5), salary_max=D(0)).source == NONE


def test_structured_range_is_ordered_and_one_sided_values_kept() -> None:
    """FR-23: min and max are put in order; a single structured bound is kept as given."""
    swapped = extract_salary(salary_min=D(80000), salary_max=D(60000), period_raw="year")
    assert (swapped.minimum, swapped.maximum) == (D(60000), D(80000))
    only_max = extract_salary(salary_max=D(60000), period_raw="year")
    assert (only_max.minimum, only_max.maximum) == (None, D(60000))


def test_spa_is_not_a_per_annum_cue() -> None:
    """v0.x lesson: 'spa' must not read as 'pa', so small figures stay unclassified."""
    assert _text("Office has a spa and gym. £700-£800") == ExtractedSalary(
        None, None, None, None, NONE
    )


def test_text_scan_is_bounded() -> None:
    """NFR-2: a salary after the scan limit is ignored and hostile text stays fast."""
    far = "x " * 50_000 + "£60,000"
    assert _text(far).source == NONE
    assert _text("£1," * 50_000).source in {TEXT, NONE}


_AMOUNT = st.integers(min_value=10_000, max_value=500_000)


@given(_AMOUNT, _AMOUNT)
def test_gbp_range_roundtrip(a: int, b: int) -> None:
    """FR-23 property: a formatted GBP annual range is recovered exactly, in order."""
    low, high = sorted((a, b))
    result = _text(f"Salary £{low:,} - £{high:,} per annum")
    assert (result.minimum, result.maximum) == (Decimal(low), Decimal(high))
    assert (result.currency, result.period, result.source) == ("GBP", Y, TEXT)


@given(st.integers(min_value=20, max_value=900), st.integers(min_value=20, max_value=900))
def test_k_suffix_range(a: int, b: int) -> None:
    """FR-23 property: '50-60k' style ranges scale both bounds."""
    low, high = sorted((a, b))
    result = _text(f"{low}-{high}k")
    assert (result.minimum, result.maximum) == (Decimal(low * 1000), Decimal(high * 1000))


@given(st.text(max_size=300))
def test_total_and_well_formed(text: str) -> None:
    """FR-23 property: never raises; bounds are non-negative and ordered; source matches values."""
    result = _text(text)
    for bound in (result.minimum, result.maximum):
        assert bound is None or bound >= 0
    if result.minimum is not None and result.maximum is not None:
        assert result.minimum <= result.maximum
    assert (result.source == NONE) == (result.minimum is None and result.maximum is None)


@given(
    st.one_of(st.none(), st.decimals(min_value=-10, max_value=10**6, allow_nan=False, places=2)),
    st.one_of(st.none(), st.decimals(min_value=-10, max_value=10**6, allow_nan=False, places=2)),
    st.text(max_size=100),
)
def test_structured_total(low: Decimal | None, high: Decimal | None, text: str) -> None:
    """FR-23 property: any structured pair plus text yields an ordered, non-negative result."""
    result = extract_salary(salary_min=low, salary_max=high, text=text)
    if result.minimum is not None and result.maximum is not None:
        assert 0 <= result.minimum <= result.maximum


# ---------------------------------------------------------------------------------------------
# T51: normalisation to annual GBP
# ---------------------------------------------------------------------------------------------

CONFIG = SalarySettings()  # 220 working days of 7.5 hours (v0.x constants)


def _annual(
    text: str, settings: SalarySettings = CONFIG, *, uk_source: bool = True
) -> AnnualSalary:
    return annualise_salary(_text(text), settings, uk_source=uk_source)


def test_ac23_annual_gbp_ranges() -> None:
    """AC-23: day, bare-k and hourly examples become annual GBP; no pay stays null."""
    day = _annual("GBP 400-500 per day")
    assert (day.annual_gbp_min, day.annual_gbp_max) == (D(88_000), D(110_000))
    year = _annual("50-60k")
    assert (year.annual_gbp_min, year.annual_gbp_max) == (D(50_000), D(60_000))
    hour = _annual("30 per hour")
    assert (hour.annual_gbp_min, hour.annual_gbp_max) == (D(49_500), D(49_500))
    none = _annual("Competitive salary")
    assert (none.annual_gbp_min, none.annual_gbp_max) == (None, None)


def test_missing_currency_assumed_gbp_for_uk_sources_and_recorded() -> None:
    """FR-23, PLAN s12 item 15: an unstated currency is GBP for UK sources, recorded."""
    uk = _annual("50-60k")
    assert uk.annual_gbp_min == D(50_000)
    assert "currency_assumed_gbp" in uk.provenance["assumptions"]
    elsewhere = _annual("50-60k", uk_source=False)
    assert (elsewhere.annual_gbp_min, elsewhere.annual_gbp_max) == (None, None)
    assert elsewhere.provenance["status"] == "currency_missing"


def test_stated_gbp_has_no_assumption() -> None:
    """FR-23: a stated currency is not recorded as an assumption."""
    assert _annual("£60,000").provenance["assumptions"] == []


def test_normalisation_constants_from_config() -> None:
    """FR-23: day and hour conversion constants come from configuration, not code."""
    custom = SalarySettings(working_days_per_year=200, hours_per_day=Decimal(8))
    assert _annual("£500 per day", custom).annual_gbp_min == D(100_000)
    assert _annual("£50 per hour", custom).annual_gbp_min == D(80_000)
    assert _annual("£4,000 per month", custom).annual_gbp_min == D(48_000)
    assert _annual("£500 per day").annual_gbp_min == D(110_000)


def test_constants_read_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-23, FR-46: the constants are reachable as ODYSSEAN_SALARY_* variables."""
    monkeypatch.setenv("ODYSSEAN_SALARY_WORKING_DAYS_PER_YEAR", "200")
    monkeypatch.setenv("ODYSSEAN_SALARY_FX_TO_GBP", '{"USD": "0.8"}')
    configured = Settings(_env_file=None).salary
    assert configured.working_days_per_year == 200
    assert configured.fx_to_gbp == {"USD": D("0.8")}


def test_foreign_currency_needs_configured_rate() -> None:
    """FR-23: no invented exchange rates; a non-GBP salary is converted only with a set rate."""
    unconfigured = _annual("$120k-150k")
    assert (unconfigured.annual_gbp_min, unconfigured.annual_gbp_max) == (None, None)
    assert unconfigured.provenance["status"] == "no_fx_rate"
    rated = _annual("$120k-150k", SalarySettings(fx_to_gbp={"USD": D("0.8")}))
    assert (rated.annual_gbp_min, rated.annual_gbp_max) == (D(96_000), D(120_000))
    assert rated.provenance["fx_rate"] == "0.8"


def test_unknown_period_gives_no_annual_figure() -> None:
    """FR-23: a salary with an unknown period is kept as posted but never annualised."""
    result = annualise_salary(
        ExtractedSalary(D(700), D(800), "GBP", SalaryPeriod.UNKNOWN, STRUCT), CONFIG
    )
    assert (result.annual_gbp_min, result.annual_gbp_max) == (None, None)
    assert result.provenance["status"] == "unknown_period"


def test_one_sided_ranges_stay_one_sided() -> None:
    """FR-23: 'up to' and 'from' keep their open end as null."""
    up_to = _annual("Up to £70k")
    assert (up_to.annual_gbp_min, up_to.annual_gbp_max) == (None, D(70_000))
    from_ = _annual("From £600 per day")
    assert (from_.annual_gbp_min, from_.annual_gbp_max) == (D(132_000), None)


@given(
    st.integers(min_value=50, max_value=3_000),
    st.integers(min_value=50, max_value=3_000),
    st.sampled_from([SalaryPeriod.DAY, SalaryPeriod.HOUR, SalaryPeriod.MONTH, SalaryPeriod.YEAR]),
)
def test_annualisation_is_monotonic_and_ordered(a: int, b: int, period: SalaryPeriod) -> None:
    """FR-23 property: larger amounts never give smaller annual figures; min stays <= max."""
    low, high = sorted((a, b))
    lower = annualise_salary(ExtractedSalary(D(low), D(low), "GBP", period, TEXT), CONFIG)
    upper = annualise_salary(ExtractedSalary(D(low), D(high), "GBP", period, TEXT), CONFIG)
    assert lower.annual_gbp_min is not None
    assert upper.annual_gbp_min is not None
    assert upper.annual_gbp_max is not None
    assert upper.annual_gbp_min <= upper.annual_gbp_max
    assert lower.annual_gbp_max is not None
    assert lower.annual_gbp_max <= upper.annual_gbp_max
