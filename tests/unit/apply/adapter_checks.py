"""Shared assertions for the per-ATS adapter tests (A34 to A36); not a test module itself."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from odyssean.apply.adapters.base import AtsAdapter, check_adapter_contract
from odyssean.apply.adapters.registry import default_registry
from odyssean.apply.allowlist import Allowlist
from odyssean.apply.guard import Action, ActionDenied, ActionGuard, ElementInfo

FIXTURE_ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "apply"


def truth_submit_labels(pack: str) -> set[str]:
    paths = sorted((FIXTURE_ROOT / pack).glob("*.truth.json"))
    return {json.loads(p.read_text("utf-8"))["submit_label"] for p in paths}


def assert_contract_and_registry(adapter: AtsAdapter) -> None:
    assert check_adapter_contract(adapter, FIXTURE_ROOT) == []
    assert default_registry().get(adapter.name) is not None
    for host in adapter.hosts:
        assert default_registry().for_url(f"https://{host}/acme/1") is not None


def assert_submit_labels_cover_pack(adapter: AtsAdapter) -> None:
    """Every submit label in the pack's truth files is a declared label (case-insensitive)."""
    declared = {label.casefold() for label in adapter.submit_labels}
    assert {s.casefold() for s in truth_submit_labels(adapter.fixture_pack)} <= declared


def assert_guard_blocks_submit_clicks(adapter: AtsAdapter) -> None:
    """The adapter's labels, passed to ActionGuard, make a click on that button a denial."""
    guard = ActionGuard(Allowlist(adapter.hosts), extra_submit_labels=adapter.submit_labels)
    for label in adapter.submit_labels:
        button = ElementInfo(tag="button", type="button", name=label, in_form=False)
        with pytest.raises(ActionDenied):
            guard.authorize(Action("click", element=button))


def assert_captcha_indicators_cover_hostile_pack(adapter: AtsAdapter) -> None:
    """FR-6: the indicators name the reCAPTCHA iframe and Turnstile stand-in of the hostile pack."""
    joined = " ".join(adapter.captcha_indicators).casefold()
    for token in ("recaptcha", "hcaptcha", "turnstile"):
        assert token in joined
    hostile = (FIXTURE_ROOT / "hostile" / "h01.html").read_text("utf-8").casefold()
    assert "recaptcha" in hostile
