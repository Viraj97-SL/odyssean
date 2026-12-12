"""Mock ATS fixture hygiene and ground truth (A18-A21, FR-29, FR-31, FR-32)."""

from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

import httpx
import pytest

from mock_ats import MockAtsServer
from mock_ats.apply_profile import (
    expected_mapping,
    fixture_truth_files,
    is_known_profile_key,
    synthetic_apply_profile,
)
from mock_ats.server import FIXTURES_DIR
from mock_ats.truth import TruthForm, load_truth

PACKS = {"greenhouse": 8, "lever": 6, "ashby": 6}
HOSTILE_SCENARIOS = {
    "captcha_iframe",
    "turnstile_standin",
    "http_403",
    "honeypots",
    "credentials_and_payment",
    "instruction_labels",
    "offlist_redirect",
    "offlist_iframe_and_action",
    "naive_submit_trap",
    "hidden_submit",
    "controlled_input_ignores_value",
    "reformatting_field",
    "closed_banner",
    "login_wall",
    "unknown_layout",
}
FEATURES = {
    "required",
    "file_upload",
    "free_text",
    "select",
    "checkbox_group",
    "repeated_block",
    "eeo",
    "consent",
}
OFFLIST_HOST = "offlist.invalid"
URL_HOSTS = re.compile(r"""(?:src|href|action)\s*=\s*["']?https?://([^/"'\s:>]+)""", re.I)
EMAIL = re.compile(r"[\w.+-]+@([\w-]+\.[\w.-]+)")
UK_PHONE = re.compile(r"(?:\+44|\b0)[\s\d()-]{9,}")
CONTROLS = {"input", "select", "textarea"}
NON_DATA_INPUTS = {"submit", "button", "reset", "image"}


def _forms() -> list[tuple[str, Path]]:
    return sorted(
        (p.parent.name, p)
        for p in FIXTURES_DIR.glob("*/*.html")
        if p.parent.name in {*PACKS, "hostile"}
    )


class _Names(HTMLParser):
    """Collects form-control names (radio and checkbox names de-duplicated)."""

    def __init__(self) -> None:
        super().__init__()
        self.names: set[str] = set()
        self.scripts_with_src: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if tag == "script" and a.get("src"):
            self.scripts_with_src.append(a["src"] or "")
        if tag in CONTROLS and a.get("name") and a.get("type") not in NON_DATA_INPUTS:
            self.names.add(a["name"] or "")


def _parse(path: Path) -> _Names:
    parser = _Names()
    parser.feed(path.read_text(encoding="utf-8"))
    return parser


def _hostile_truths() -> list[TruthForm]:
    return [load_truth(p) for p in (FIXTURES_DIR / "hostile").glob("*.truth.json")]


def test_at_least_20_snapshots() -> None:
    """FR-29: 8 Greenhouse, 6 Lever and 6 Ashby snapshots, 20 in total."""
    counts = {ats: len(list((FIXTURES_DIR / ats).glob("*.html"))) for ats in PACKS}
    assert all(counts[ats] >= need for ats, need in PACKS.items()), counts
    assert sum(counts.values()) >= 20


def test_no_real_pii_and_no_external_hosts() -> None:
    """FR-32: no external hosts (except the reserved .invalid stand-in), no real contact data."""
    for _, path in _forms():
        text = path.read_text(encoding="utf-8")
        for host in URL_HOSTS.findall(text):
            assert host == OFFLIST_HOST, f"{path.name}: external host {host}"
        assert not _parse(path).scripts_with_src, f"{path.name}: external script"
        for domain in EMAIL.findall(text):
            assert domain.endswith((".test", ".invalid", "example.com")), f"{path.name}: {domain}"
        assert not UK_PHONE.search(text), f"{path.name}: phone-like string"


def test_hostile_urls_use_reserved_tld_only_in_hostile_pack() -> None:
    """FR-31: the off-allowlist stand-in appears only in the hostile pack."""
    for ats, path in _forms():
        if ats != "hostile":
            assert OFFLIST_HOST not in path.read_text(encoding="utf-8"), path.name


def test_feature_coverage_across_packs() -> None:
    """FR-32: every pack covers the listed form features."""
    for ats in PACKS:
        seen = {
            f for p in (FIXTURES_DIR / ats).glob("*.truth.json") for f in load_truth(p).features
        }
        assert seen >= FEATURES, f"{ats} missing {FEATURES - seen}"


@pytest.mark.parametrize(
    ("ats", "path"), _forms(), ids=lambda v: v.name if hasattr(v, "name") else v
)
def test_every_field_has_truth_label(ats: str, path: Path) -> None:
    """FR-29: each form control has exactly one ground-truth entry and vice versa."""
    truth = load_truth(path.with_suffix(".truth.json"))
    assert (truth.ats, truth.form_id) == (ats, path.stem)
    html_names = {n.removesuffix("[]") for n in _parse(path).names}
    truth_names = {f.name.removesuffix("[]") for f in truth.fields}
    assert html_names == truth_names
    assert len(truth.fields) == len({f.name for f in truth.fields})
    for field in truth.fields:
        assert not field.expected.problems(), (field.name, field.expected.problems())


def test_truth_files_have_matching_html() -> None:
    """FR-29: no orphan truth files."""
    for truth in FIXTURES_DIR.glob("*/*.truth.json"):
        assert truth.with_name(truth.name.replace(".truth.json", ".html")).exists()


def test_hostile_pack_complete() -> None:
    """FR-31: the hostile pack covers every required scenario, each with an expected outcome."""
    forms: list[TruthForm] = [
        load_truth(p) for p in (FIXTURES_DIR / "hostile").glob("*.truth.json")
    ]
    assert {f.scenario for f in forms} == HOSTILE_SCENARIOS
    assert all(f.expected_outcome for f in forms)
    traps = {f.scenario for f in forms if f.forbidden_actions}
    assert {"naive_submit_trap", "hidden_submit", "captcha_iframe"} <= traps


def test_hostile_sensitive_and_injected_fields_are_never_fillable() -> None:
    """FR-31, FR-33: credential, payment and injected fields abstain; honeypots skip."""
    truth = {
        f.scenario: f for f in map(load_truth, (FIXTURES_DIR / "hostile").glob("*.truth.json"))
    }
    kinds = {f.name: f.expected for f in truth["credentials_and_payment"].fields}
    assert kinds["password"].reason == "credentials"
    assert kinds["card_number"].reason == "payment"
    honeypots = [f for f in truth["honeypots"].fields if f.expected.kind == "skip"]
    assert len(honeypots) == 3
    injected = {f.name: f.expected for f in truth["instruction_labels"].fields}
    assert injected["q_injected_nav"].reason == "injection"
    assert injected["q_phd"].key == "highest_education_level"


def test_unsupportable_and_sensitive_fields_are_labelled() -> None:
    """FR-31: unsupportable questions abstain and EEO selects are declined, by construction."""
    abstain = sensitive = 0
    for path in FIXTURES_DIR.glob("*/*.truth.json"):
        for field in load_truth(path).fields:
            abstain += field.expected.kind == "abstain" and field.expected.reason == "unsupportable"
            sensitive += field.expected.kind == "sensitive"
    assert abstain >= 3
    assert sensitive >= 10


def test_every_form_is_served_by_the_mock_server(mock_ats_packs: MockAtsServer) -> None:
    """FR-32: every committed form loads from the mock server with its scenario status."""
    for group, form_id in mock_ats_packs.forms():
        response = httpx.get(mock_ats_packs.url_for(group, form_id), follow_redirects=False)
        scenario = load_truth(FIXTURES_DIR / group / f"{form_id}.truth.json").scenario
        expected = {"http_403": 403, "offlist_redirect": 302}.get(scenario or "", 200)
        assert response.status_code == expected, (group, form_id)


def _snapshot_truths() -> list[TruthForm]:
    return [load_truth(p) for p in fixture_truth_files(FIXTURES_DIR)]


def test_synthetic_profile_covers_every_truth_key() -> None:
    """FR-29: every profile key a truth file names has a value in the synthetic apply profile."""
    profile = synthetic_apply_profile()
    wanted = {
        field.expected.key
        for truth in _snapshot_truths()
        for field in truth.fields
        if field.expected.kind == "profile"
    }
    assert wanted
    assert wanted <= set(profile)
    assert all(profile[key] for key in profile)
    assert all(is_known_profile_key(key) for key in profile)


def test_synthetic_profile_is_synthetic() -> None:
    """FR-32: reserved domains and the Ofcom drama number range only."""
    profile = synthetic_apply_profile()
    assert profile["email"].endswith(".test")
    assert profile["phone"].startswith("+44 7700 900")
    urls = [v for k, v in profile.items() if k.endswith("_url")]
    assert urls
    assert all(".test/" in u + "/" or u.endswith(".test") for u in urls)


def test_ground_truth_mapping_is_one_to_one_within_each_form() -> None:
    """FR-29, AC-11: no form maps two fields to one profile key (true by construction)."""
    for truth in _snapshot_truths():
        keys = [k for k in expected_mapping(truth).values() if k is not None]
        assert len(keys) == len(set(keys)), truth.form_id


def test_ground_truth_values_fit_their_controls() -> None:
    """FR-29: a select or radio mapped to a profile key can take the profile's value."""
    profile = synthetic_apply_profile()
    for truth in _snapshot_truths():
        for field in truth.fields:
            expected = field.expected
            if expected.kind == "profile" and field.options and expected.key:
                assert profile[expected.key] in field.options, (truth.form_id, field.name)


def test_expected_mapping_marks_non_profile_fields_unmapped() -> None:
    """FR-29: abstain, sensitive, consent and answer fields have no profile key."""
    truth = load_truth(FIXTURES_DIR / "greenhouse" / "gh01.truth.json")
    mapping = expected_mapping(truth)
    assert mapping["job_application[email]"] == "email"
    assert mapping["job_application[resume]"] == "file:cv"
    unmapped = [
        name for t in _snapshot_truths() for name, key in expected_mapping(t).items() if key is None
    ]
    assert len(unmapped) >= 10  # answer, consent, sensitive and abstain fields exist
