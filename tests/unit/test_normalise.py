"""FR-16 (AC-16): text, company, URL, timestamp and location normalisation."""

import hashlib
from datetime import UTC, datetime, timedelta, timezone

import pytest
from hypothesis import given
from hypothesis import strategies as st

from odyssean.normalise.company import COMPANY_ALIASES, normalise_company
from odyssean.normalise.language import detect_language
from odyssean.normalise.location import ParsedLocation, parse_location
from odyssean.normalise.text import clean_description, html_to_text
from odyssean.normalise.timestamps import parse_timestamp
from odyssean.normalise.uk_places import CITY_REGION, POSTCODE_AREA_REGION
from odyssean.normalise.urls import canonical_url, dedupe_urls


def test_html_cap_and_company_norm() -> None:
    """AC-16 (part 1): 20,000 characters of HTML become capped plain text with truncated=true."""
    html = "<div><p>" + ("Build <b>models</b> &amp; ship them. " * 600) + "</p></div>"
    assert len(html) > 20_000
    cleaned = clean_description(html, max_chars=5_000)
    assert "<" not in cleaned.text
    assert ">" not in cleaned.text
    assert "&amp;" not in cleaned.text
    assert "models & ship" in cleaned.text
    assert len(cleaned.text) <= 5_000
    assert cleaned.truncated is True


def test_short_description_not_truncated() -> None:
    """FR-16: truncated is false when the cap is not hit."""
    cleaned = clean_description("<p>Hello   world</p>", max_chars=5_000)
    assert cleaned.text == "Hello world"
    assert cleaned.truncated is False


def test_description_hash_is_stable_sha256_of_full_text() -> None:
    """FR-16: the hash covers the whole normalised text, so edits past the cap still change it."""
    a = clean_description("<p>" + "x " * 5_000 + "alpha</p>", max_chars=100)
    b = clean_description("<p>" + "x " * 5_000 + "beta</p>", max_chars=100)
    assert a.text == b.text
    assert a.description_hash != b.description_hash
    expected = hashlib.sha256(html_to_text("<p>Hi there</p>").encode()).hexdigest()
    assert clean_description("<p>Hi   there</p>", max_chars=100).description_hash == expected


def test_scripts_styles_and_comments_are_dropped() -> None:
    """NFR-2: script content is never kept, HTML is never rendered."""
    html = "<style>p{}</style><script>alert(1)</script><!-- note --><p>Keep</p>"
    assert html_to_text(html) == "Keep"


def test_block_structure_becomes_line_breaks_and_bullets() -> None:
    """FR-16: paragraphs, list items and line breaks survive as readable plain text."""
    html = "<h2>Role</h2><p>One</p><ul><li>Python</li><li>SQL</li></ul>line<br>next"
    assert html_to_text(html) == "Role\n\nOne\n\n- Python\n- SQL\n\nline\nnext"


def test_plain_text_input_passes_through() -> None:
    """FR-16: non-HTML descriptions are only whitespace-normalised."""
    assert html_to_text("  plain   text \n\n\n\n here ") == "plain text\n\nhere"


def test_input_is_size_bounded_and_deep_nesting_is_safe() -> None:
    """NFR-2: parsers are size-bounded and survive hostile nesting."""
    deep = "<div>" * 20_000 + "core" + "</div>" * 20_000
    assert "core" in html_to_text(deep)
    huge = "<p>" + "a" * 5_000_000
    cleaned = clean_description(huge, max_chars=1_000, max_input_chars=100_000)
    assert cleaned.truncated is True
    assert len(cleaned.text) <= 1_000


@given(st.text(max_size=400))
def test_html_to_text_total_and_tag_free(raw: str) -> None:
    """FR-16 property: any string yields text without markup characters from tags, never raises."""
    text = html_to_text(raw)
    assert text == text.strip()
    assert "\r" not in text
    assert "\n\n\n" not in text


@given(st.text(max_size=300), st.integers(min_value=1, max_value=200))
def test_cap_property(raw: str, cap: int) -> None:
    """FR-16 property: output never exceeds the cap, truncated iff the text was longer."""
    full = html_to_text(raw)
    cleaned = clean_description(raw, max_chars=cap)
    assert len(cleaned.text) <= cap
    assert cleaned.truncated == (len(full) > cap)


def test_company_norm_variants() -> None:
    """AC-16 (part 2): Ltd, Limited and PLC variants of one company map to one normalised name."""
    variants = ["Acme Ltd", "Acme Limited", "ACME PLC", "Acme Ltd.", "Acme (UK) Limited", "acme"]
    assert {normalise_company(v) for v in variants} == {"acme"}
    assert normalise_company("A.C.M.E. p.l.c.") == "acme"
    assert normalise_company("The Acme Group Holdings Inc") == "acme group holdings"
    assert normalise_company("Smith & Co") == "smith"
    assert normalise_company("Smith & Jones LLP") == "smith and jones"


def test_company_alias_table() -> None:
    """FR-16: known aliases collapse to one key after suffix stripping."""
    assert normalise_company("Facebook UK Ltd") == normalise_company("Meta Platforms, Inc.")
    assert normalise_company("Google DeepMind") == normalise_company(
        "DeepMind Technologies Limited"
    )


def test_company_name_that_is_only_a_suffix_is_kept() -> None:
    """FR-16: never normalise a non-blank name down to nothing."""
    assert normalise_company("Limited") == "limited"


def test_blank_company_rejected() -> None:
    """FR-16: a blank company name is an error the normaliser turns into a reject (FR-2)."""
    with pytest.raises(ValueError, match="blank"):
        normalise_company("  \t ")


def test_alias_table_values_are_fixed_points() -> None:
    """FR-16: alias targets are already normalised, so normalisation is idempotent."""
    for target in COMPANY_ALIASES.values():
        assert normalise_company(target) == target


@given(st.text(min_size=1, max_size=60).filter(lambda t: t.strip() != ""))
def test_company_normalisation_idempotent(name: str) -> None:
    """FR-16 property: normalising twice equals normalising once; result is never blank."""
    once = normalise_company(name)
    assert once
    assert normalise_company(once) == once
    assert once == once.casefold()


def test_canonical_url_rules() -> None:
    """FR-16: lower-case host, https, no fragment, tracking params and credentials removed."""
    raw = "HTTP://User:pw@Jobs.Example.COM:443/Roles/123/?utm_source=x&b=2&a=1&gclid=zz#apply"
    assert canonical_url(raw) == "https://jobs.example.com/Roles/123?a=1&b=2"
    assert canonical_url("https://jobs.example.com/") == "https://jobs.example.com/"
    assert canonical_url("https://example.com:8443/x") == "https://example.com:8443/x"


@pytest.mark.parametrize(
    "bad", ["", "ftp://example.com/x", "javascript:alert(1)", "not a url", "https://"]
)
def test_canonical_url_rejects_unusable_urls(bad: str) -> None:
    """NFR-2: only http(s) URLs with a host are accepted."""
    with pytest.raises(ValueError, match="url"):
        canonical_url(bad)


def test_dedupe_urls_keeps_first_in_order() -> None:
    """FR-16: de-duplicated canonical URLs; unusable ones are dropped."""
    urls = [
        "https://a.example/x?utm_medium=m",
        "https://A.example/x/",
        "ftp://nope",
        "https://b.example/",
    ]
    assert dedupe_urls(urls) == ["https://a.example/x", "https://b.example/"]


@given(
    st.from_regex(
        r"https?://[a-z]{1,8}\.(com|org)(/[a-zA-Z0-9]{0,6}){0,3}(\?[a-z]{1,3}=[0-9]{1,2}){0,1}",
        fullmatch=True,
    )
)
def test_canonical_url_idempotent(url: str) -> None:
    """FR-16 property: canonicalising a canonical URL changes nothing."""
    once = canonical_url(url)
    assert canonical_url(once) == once


def test_timestamps_become_utc() -> None:
    """FR-16: every accepted timestamp form is returned as an aware UTC datetime."""
    expected = datetime(2026, 3, 1, 9, 30, tzinfo=UTC)
    assert parse_timestamp("2026-03-01T09:30:00Z") == expected
    assert parse_timestamp("2026-03-01T10:30:00+01:00") == expected
    assert parse_timestamp("2026-03-01 09:30:00") == expected
    assert parse_timestamp("Sun, 01 Mar 2026 09:30:00 GMT") == expected
    assert parse_timestamp(expected.timestamp()) == expected
    assert parse_timestamp(int(expected.timestamp() * 1000)) == expected
    assert parse_timestamp(str(int(expected.timestamp()))) == expected
    assert parse_timestamp(datetime(2026, 3, 1, 9, 30)) == expected
    assert parse_timestamp("2026-03-01") == datetime(2026, 3, 1, tzinfo=UTC)
    aware = datetime(2026, 3, 1, 10, 30, tzinfo=timezone(timedelta(hours=1)))
    assert parse_timestamp(aware) == expected


@pytest.mark.parametrize(
    "bad",
    [
        None,
        "",
        "  ",
        "yesterday",
        "2026-13-45",
        "99999999999999999999",
        float("nan"),
        float("inf"),
        10**400,
        True,
    ],
)
def test_unparsable_timestamps_are_none(bad: object) -> None:
    """FR-2: unparsable values give None; the normaliser decides whether that is a reject."""
    assert parse_timestamp(bad) is None


_OFFSETS = st.integers(min_value=-23 * 60, max_value=23 * 60).map(
    lambda minutes: timezone(timedelta(minutes=minutes))
)


@given(
    st.datetimes(min_value=datetime(1971, 1, 2), max_value=datetime(2099, 1, 1), timezones=_OFFSETS)
)
def test_parse_timestamp_roundtrip_property(moment: datetime) -> None:
    """FR-16 property: ISO strings with any offset come back as the same instant in UTC."""
    parsed = parse_timestamp(moment.isoformat())
    assert parsed is not None
    assert parsed.utcoffset() == timedelta(0)
    assert parsed == moment


@pytest.mark.parametrize(
    ("raw", "city", "region", "country"),
    [
        ("London", "London", "London", "GB"),
        ("London, UK", "London", "London", "GB"),
        ("  LONDON , England, United Kingdom ", "London", "London", "GB"),
        ("Hybrid - Greater London", "London", "London", "GB"),
        ("London, WC2B 5LX", "London", "London", "GB"),
        ("WC2B5LX", "London", "London", "GB"),
        ("Manchester, M1 1AA", "Manchester", "North West", "GB"),
        ("Cambridge Science Park", "Cambridge", "East of England", "GB"),
        ("Newcastle upon Tyne", "Newcastle", "North East", "GB"),
        ("Edinburgh, Scotland", "Edinburgh", "Scotland", "GB"),
        ("Cardiff (Hybrid)", "Cardiff", "Wales", "GB"),
        ("Belfast, Northern Ireland", "Belfast", "Northern Ireland", "GB"),
        ("Slough, SL1 1AA", "Slough", "South East", "GB"),
        ("Macclesfield, SK10 1AA", None, "North West", "GB"),
        ("Scotland", None, "Scotland", "GB"),
        ("Remote - UK", None, None, "GB"),
        ("United Kingdom", None, None, "GB"),
        ("Remote", None, None, None),
        ("Berlin, Germany", None, None, "DE"),
        ("Cambridge, MA", None, None, "US"),
        ("London, ON", None, None, "CA"),
        ("New York, NY, USA", None, None, "US"),
        ("Dublin, Ireland", None, None, "IE"),
        ("Remote - UK or Ireland", None, None, "GB"),
        ("", None, None, None),
        (None, None, None, None),
        ("Somewhere Unknown", None, None, None),
    ],
)
def test_location_parsing(
    raw: str | None, city: str | None, region: str | None, country: str | None
) -> None:
    """FR-16 (AC-16): UK-focused city/region/country; the raw string stays on the record."""
    assert parse_location(raw) == ParsedLocation(city=city, region=region, country=country)


def test_london_new_york_and_york_do_not_collide() -> None:
    """FR-16: 'New York' must not be read as the UK city York."""
    assert parse_location("New York").country == "US"
    assert parse_location("York").city == "York"


@given(
    st.sampled_from(sorted(CITY_REGION)), st.sampled_from(["", ", UK", " (Hybrid)", ", England"])
)
def test_every_known_city_resolves(city: str, suffix: str) -> None:
    """FR-16 property: every city in the table resolves to itself, its region and GB."""
    parsed = parse_location(f"{city.upper()}{suffix}")
    assert parsed == ParsedLocation(city=city, region=CITY_REGION[city], country="GB")


@given(
    st.sampled_from(sorted(POSTCODE_AREA_REGION)),
    st.integers(1, 9),
    st.integers(1, 9),
    st.from_regex(r"[A-Z]{2}", fullmatch=True),
)
def test_every_postcode_area_gives_its_region(
    area: str, district: int, sector: int, unit: str
) -> None:
    """FR-16 property: a full postcode (spaced or not) yields the area's region in GB."""
    for code in (f"{area}{district} {sector}{unit}", f"{area}{district}{sector}{unit}"):
        parsed = parse_location(f"Somewhere {code}")
        assert parsed.region == POSTCODE_AREA_REGION[area]
        assert parsed.country == "GB"


@given(st.text(max_size=200))
def test_parse_location_total(raw: str) -> None:
    """FR-16 property: any string parses without error; a city implies a region and GB."""
    parsed = parse_location(raw)
    if parsed.city is not None:
        assert parsed.region is not None
        assert parsed.country == "GB"


def test_location_parse_is_size_bounded() -> None:
    """NFR-2: hostile long input is cut before matching."""
    assert parse_location("x" * 1_000_000 + ", London").city is None


_EN = (
    "We are looking for an experienced machine learning engineer to join our team. You will "
    "work with data scientists and product managers to build models that are used by "
    "millions of customers. The role is based in London and you will have the chance to grow."
)
_DE = (
    "Wir suchen eine erfahrene Data Scientistin für unser Team in Berlin. Sie arbeiten mit "
    "den Kollegen zusammen und entwickeln Modelle, die von unseren Kunden genutzt werden. "
    "Ihre Aufgaben sind vielfältig und Sie haben die Möglichkeit, sich weiterzuentwickeln."
)
_FR = (
    "Nous recherchons un ingénieur en apprentissage automatique pour rejoindre notre équipe "
    "à Paris. Vous travaillerez avec les data scientists dans un environnement stimulant et "
    "vous aurez la possibilité de développer des modèles pour nos clients."
)
_ES = (
    "Buscamos un ingeniero de aprendizaje automático para unirse a nuestro equipo en Madrid. "
    "Trabajarás con los científicos de datos para desarrollar modelos que son utilizados por "
    "nuestros clientes y tendrás la oportunidad de crecer en la empresa."
)


@pytest.mark.parametrize(("text", "code"), [(_EN, "en"), (_DE, "de"), (_FR, "fr"), (_ES, "es")])
def test_language_flag(text: str, code: str) -> None:
    """FR-16: the detected language is recorded so non-English postings can be flagged."""
    assert detect_language(text) == code


@pytest.mark.parametrize(
    "text", ["", "Hello", "Python SQL AWS Docker Kubernetes PyTorch", "1234 5678 !!!"]
)
def test_language_unknown_when_too_little_evidence(text: str) -> None:
    """FR-16: short or vocabulary-only text is not guessed."""
    assert detect_language(text) is None


@given(st.text(max_size=500))
def test_detect_language_total(text: str) -> None:
    """FR-16 property: never raises; result is None or a two-letter code."""
    result = detect_language(text)
    assert result is None or len(result) == 2


def test_invalid_records_go_to_rejects() -> None:
    """AC-2: an empty title, an unparseable date and a missing company each give a reject."""
    from odyssean.domain.raw import RawPosting
    from odyssean.normalise.pipeline import RejectReason, normalise_posting

    def raw(job_id: str, **fields: object) -> RawPosting:
        base: dict[str, object] = {
            "source": "greenhouse",
            "source_job_id": job_id,
            "fetched_at": datetime(2026, 12, 12, tzinfo=UTC),
            "source_url": f"https://example.com/jobs/{job_id}",
            "title": "ML Engineer",
            "company_name": "Acme Ltd",
        }
        return RawPosting(**{**base, **fields})

    bad = [
        raw("1", title="   "),
        raw("2", posted_at_raw="sometime soon"),
        raw("3", company_name=None),
    ]
    results = [normalise_posting(p, description_max_chars=5_000) for p in bad]
    assert [r.job for r in results] == [None, None, None]
    assert [r.reasons for r in results] == [
        (RejectReason.EMPTY_TITLE,),
        (RejectReason.UNPARSEABLE_DATE,),
        (RejectReason.MISSING_COMPANY,),
    ]
