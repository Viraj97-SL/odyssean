"""FR-9 (AC-9), T-34, C35: the gate fails closed and never prints identifiers."""

import pytest

from odyssean.privacy.gate import GateBlockedError, RedactionGate, find_residuals
from odyssean.privacy.redaction import Redactor
from odyssean.privacy.spans import EntityLabel, PiiSpan
from odyssean.profile.models import Identity

IDENTITY = Identity(
    name="Marlowe Quill",
    email="marlowe.quill@example.com",
    phone="07700 900101",
    address="14 Placeholder Row, Manchester",
    postcode="ZZ1 1AA",
    linkedin="https://www.linkedin.com/in/synthetic-marlowe-quill",
)
CV = (
    "Marlowe Quill\nmarlowe.quill@example.com | 07700 900101\n"
    "14 Placeholder Row, Manchester ZZ1 1AA\nPython engineer at Northwind Traders."
)


class _Names:
    name = "names"

    def __init__(self, hits: dict[str, EntityLabel]) -> None:
        self._hits = hits

    def detect(self, text: str) -> list[PiiSpan]:
        found = []
        for word, label in self._hits.items():
            at = text.find(word)
            if at >= 0:
                found.append(PiiSpan(start=at, end=at + len(word), label=label))
        return found


class _Exploding:
    name = "boom"

    def detect(self, text: str) -> list[PiiSpan]:
        raise RuntimeError(f"model crashed on {text[:13]}")


def _gate(*detectors: object) -> RedactionGate:
    return RedactionGate(Redactor(list(detectors)))  # type: ignore[arg-type]


def test_clean_text_passes_and_is_redacted() -> None:
    gate = _gate(_Names({"Marlowe Quill": "person_name"}))
    out = gate.prepare(CV, IDENTITY)
    assert "Marlowe" not in out.text
    assert "Northwind Traders" in out.text


def test_fail_closed_no_socket() -> None:
    """A residual name (the detector missed it) blocks the call; the error carries kinds only.

    The name sits in the body: a header name is now caught by the pattern pass (EXP-009), so the
    model-miss case this test covers is a name the header rule cannot reach."""
    gate = _gate(_Names({}))
    body_name = CV.replace("Marlowe Quill\n", "Experience\nAs told to Marlowe Quill\n", 1)
    with pytest.raises(GateBlockedError) as caught:
        gate.prepare(body_name, IDENTITY)
    assert caught.value.reason == "residual_identifier"
    assert caught.value.kinds == ("name",)
    assert "Quill" not in str(caught.value)


def test_detector_exception_blocks_without_leaking() -> None:
    with pytest.raises(GateBlockedError) as caught:
        _gate(_Exploding()).prepare(CV, IDENTITY)
    assert caught.value.reason == "redaction_failed"
    assert "Marlowe" not in str(caught.value)
    assert caught.value.__cause__ is None or "Marlowe" not in str(caught.value.__cause__)


def test_missing_model_detector_blocks_when_required() -> None:
    with pytest.raises(GateBlockedError) as caught:
        RedactionGate(Redactor([])).prepare("Python engineer", IDENTITY)
    assert caught.value.reason == "model_missing"
    allowed = RedactionGate(Redactor([]), require_model_detector=False)
    assert allowed.prepare("Python engineer", IDENTITY).text == "Python engineer"


def test_local_destination_is_exempt_only_when_declared() -> None:
    gate = RedactionGate(Redactor([]))
    assert gate.prepare(CV, IDENTITY, local=True).text == CV
    with pytest.raises(GateBlockedError):
        gate.prepare(CV, IDENTITY)


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("contact MARLOWE.QUILL@EXAMPLE.COM", "email"),
        ("call +44 7700 900101 now", "phone"),
        ("call 07700-900-101", "phone"),
        ("lives near zz11aa", "postcode"),
        ("14 placeholder row", "address"),
        ("Quill led the team", "name"),
        ("profile synthetic-marlowe-quill", "linkedin"),
    ],
)
def test_residual_variants_are_found(text: str, kind: str) -> None:
    assert kind in find_residuals(text, IDENTITY)


def test_no_false_positive_on_unrelated_text() -> None:
    assert (
        find_residuals("Built pipelines on Apache Spark; 20,000,000 rows; v3.12.1", IDENTITY) == ()
    )


def test_empty_identity_has_nothing_to_find() -> None:
    assert find_residuals(CV, Identity()) == ()
