"""NFR-2, NFR-4, T-20, C39: no CV or profile content in logs, manifests or error messages.

Canaries are the synthetic persona's identity values (name, email, phone, address, postcode,
LinkedIn URL, NI number). They are registered with the log guard when a profile is parsed or
loaded, then the whole add, match and failure path is scanned.
"""

import io
import json
import logging
from collections.abc import Iterator
from pathlib import Path

import pytest
from cvgen.generate import write_persona

from match_seed import seed_jobs
from odyssean.config.logging import (
    REDACTED_PROFILE,
    clear_sensitive_values,
    configure_logging,
    redact_text,
    register_sensitive_values,
)
from odyssean.config.settings import Settings
from odyssean.domain.errors import ProfileNotFound
from odyssean.match.results import ResultsStore
from odyssean.metrics.personas import PERSONAS
from odyssean.privacy.log_guard import find_leaks, profile_sensitive_values
from odyssean.profile.models import CandidateProfile, Identity, UserFacts
from odyssean.services.cv import add_cv_file, show_profile
from odyssean.services.match import run_matching
from odyssean.services.store import cv_engine

PERSONA = PERSONAS[0]
CANARIES = (
    PERSONA.name,
    PERSONA.email,
    PERSONA.phone,
    PERSONA.address,
    PERSONA.postcode,
    PERSONA.linkedin,
)


@pytest.fixture(autouse=True)
def _clean_registry() -> Iterator[None]:
    clear_sensitive_values()
    yield
    clear_sensitive_values()
    logging.getLogger("odyssean").handlers.clear()


@pytest.fixture
def stream() -> io.StringIO:
    buffer = io.StringIO()
    configure_logging("DEBUG", stream=buffer)
    return buffer


def _profile() -> CandidateProfile:
    return CandidateProfile(
        profile_id="p1",
        parse_method="test",
        source_file_hash="0" * 64,
        identity=Identity(
            name="Zed Canaryson",
            email="zed@canary.example",
            phone="07700 900999",
            address="9 Canary Lane",
            postcode="ZZ9 9ZZ",
        ),
        user_facts=UserFacts(right_to_work="CANARY-RTW-STATUS"),
    )


def test_profile_sensitive_values_cover_identity_and_user_facts() -> None:
    """T-20: every identity field and user fact is collected; empty fields are not."""
    values = profile_sensitive_values(_profile())
    assert {"Zed Canaryson", "zed@canary.example", "07700 900999", "9 Canary Lane"} <= values
    assert {"ZZ9 9ZZ", "CANARY-RTW-STATUS"} <= values
    assert all(values)


def test_registered_values_are_redacted_case_and_space_insensitively() -> None:
    """NFR-4: a registered value is masked wherever it appears, however it is cased or spaced."""
    register_sensitive_values(profile_sensitive_values(_profile()))
    text = redact_text("failed for ZED   canaryson at 9 canary lane, ZZ99ZZ ignored")
    assert "canaryson" not in text.lower()
    assert "canary lane" not in text.lower()
    assert REDACTED_PROFILE in text


def test_short_values_are_not_registered() -> None:
    """A two-letter fragment would mangle ordinary words, so it is never registered."""
    register_sensitive_values({"Al", "  "})
    assert redact_text("Al went to the market") == "Al went to the market"


def test_args_extras_and_exceptions_are_scrubbed(stream: io.StringIO) -> None:
    """T-20: message args, extra fields and exception text all pass the guard."""
    register_sensitive_values(profile_sensitive_values(_profile()))
    log = logging.getLogger("odyssean.cv")
    try:
        raise ValueError("cannot parse CV of Zed Canaryson")
    except ValueError:
        log.exception("parse failed for %s", "zed@canary.example", extra={"who": "Zed Canaryson"})
    out = stream.getvalue()
    assert find_leaks(out, profile_sensitive_values(_profile())) == []
    assert REDACTED_PROFILE in out


def test_find_leaks_reports_values_found() -> None:
    assert find_leaks("hello Zed Canaryson", {"Zed Canaryson", "other"}) == ["Zed Canaryson"]
    assert find_leaks("nothing here", {"Zed Canaryson"}) == []


def test_canaries_absent_from_logs_manifests_errors(tmp_path: Path, stream: io.StringIO) -> None:
    """NFR-2, NFR-4, T-20: add a CV, match, then fail; no canary in logs, manifest or errors."""
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    pdf = write_persona(PERSONA, tmp_path / "cv").pdf

    added = add_cv_file(settings, pdf)
    assert added.profile.identity.email == PERSONA.email  # the canaries are in the profile
    seed_jobs(settings, [s.skill for s in added.profile.skills])
    result = run_matching(settings, added.cv_id)
    with cv_engine(settings) as engine:
        manifest = ResultsStore(engine).manifest(result.outcome.run_id)
        stored = ResultsStore(engine).list_results(added.cv_id)
    show_profile(settings)
    errors = []
    with pytest.raises(ProfileNotFound) as raised:
        show_profile(settings, "cv_missing")
    errors.append(str(raised.value))
    log = logging.getLogger("odyssean.services")
    for value in CANARIES:  # a careless log line about the CV must still be masked
        log.error("could not handle %s", value)

    blobs = [
        stream.getvalue(),
        json.dumps(manifest),
        json.dumps([m.model_dump() for m in stored], default=str),
        *errors,
    ]
    sensitive = profile_sensitive_values(added.profile)
    assert all(canary in sensitive for canary in CANARIES)
    for blob in blobs:
        assert find_leaks(blob, sensitive) == []
