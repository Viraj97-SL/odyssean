"""SPEC-006 FR-22: the role scope setting, the families it covers and their labels."""

import pytest
from pydantic import ValidationError

from odyssean.config.settings import Settings, redacted_config
from odyssean.domain.job import AI_ML_TAXONOMY, RoleFamily
from odyssean.domain.role_scope import (
    DEFAULT_ROLE_SCOPE,
    IT_ROLE_FAMILY_LABELS,
    ROLE_FAMILY_LABELS,
    RoleScope,
    families_in_scope,
    family_in_scope,
    is_ai_ml_family,
    role_family_label,
    stored_family_in_scope,
)
from odyssean.snapshot.labels import display_label


def _settings() -> Settings:
    return Settings(_env_file=None)


def test_role_scope_defaults_to_all_it_roles_and_the_snapshot_stays_ai_ml() -> None:
    """FR-22: the toolkit covers all IT roles by default; the weekly snapshot keeps AI/ML."""
    settings = _settings()
    assert DEFAULT_ROLE_SCOPE is RoleScope.IT
    assert settings.role_scope is RoleScope.IT
    assert settings.snapshot.role_scope is RoleScope.AI_ML


def test_role_scope_is_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-22: ODYSSEAN_ROLE_SCOPE widens the pipeline without touching the snapshot."""
    monkeypatch.setenv("ODYSSEAN_ROLE_SCOPE", "it")
    settings = _settings()
    assert settings.role_scope is RoleScope.IT
    assert settings.snapshot.role_scope is RoleScope.AI_ML
    assert redacted_config(settings)["role_scope"] == "it"


def test_snapshot_role_scope_is_its_own_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-22, A4: the weekly snapshot widens only when its own setting says so."""
    monkeypatch.setenv("ODYSSEAN_SNAPSHOT_ROLE_SCOPE", "it")
    settings = _settings()
    monkeypatch.setenv("ODYSSEAN_ROLE_SCOPE", "ai_ml")
    settings = _settings()
    assert settings.snapshot.role_scope is RoleScope.IT
    assert settings.role_scope is RoleScope.AI_ML


@pytest.mark.parametrize("name", ["ODYSSEAN_ROLE_SCOPE", "ODYSSEAN_SNAPSHOT_ROLE_SCOPE"])
def test_an_unknown_role_scope_is_refused(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """FR-22: only `ai_ml` and `it` are scopes."""
    monkeypatch.setenv(name, "everything")
    with pytest.raises(ValidationError):
        _settings()


def test_every_role_family_has_a_readable_label() -> None:
    """FR-22: no family is shown as its raw enum value."""
    assert set(ROLE_FAMILY_LABELS) == set(RoleFamily)
    for family in RoleFamily:
        label = role_family_label(family)
        assert "_" not in label
        assert label[0].isupper()
    assert role_family_label(RoleFamily.DEVOPS_SRE) == "DevOps / SRE / platform"
    assert role_family_label(RoleFamily.QA_TEST_ENGINEER) == "QA / test engineer"
    assert role_family_label(RoleFamily.IT_SUPPORT) == "IT support / technician"


def test_ai_ml_scope_lists_the_original_taxonomy_only() -> None:
    """FR-22: under `ai_ml` the role filter offers the eight original families."""
    assert families_in_scope(RoleScope.AI_ML) == AI_ML_TAXONOMY


def test_it_scope_lists_every_family_once_with_other_last() -> None:
    """FR-22: under `it` the role filter offers every family the classifier assigns."""
    families = families_in_scope(RoleScope.IT)
    assert set(families) == set(RoleFamily)
    assert len(families) == len(RoleFamily)
    assert families[-1] is RoleFamily.OTHER
    assert families[: len(AI_ML_TAXONOMY) - 1] == AI_ML_TAXONOMY[:-1]


def test_an_it_family_reads_as_other_under_the_ai_ml_scope() -> None:
    """FR-22, A4: the AI/ML scope keeps the series the snapshot had before SPEC-006."""
    assert family_in_scope(RoleFamily.NETWORK_ENGINEER, RoleScope.AI_ML) is RoleFamily.OTHER
    assert family_in_scope(RoleFamily.NETWORK_ENGINEER, RoleScope.IT) is RoleFamily.NETWORK_ENGINEER
    assert family_in_scope(RoleFamily.MLOPS, RoleScope.AI_ML) is RoleFamily.MLOPS
    assert stored_family_in_scope("it_support", RoleScope.AI_ML) == "other"
    assert stored_family_in_scope("it_support", RoleScope.IT) == "it_support"
    assert stored_family_in_scope("not_a_family", RoleScope.AI_ML) == "not_a_family"


def test_only_the_seven_named_families_count_as_ai_ml() -> None:
    """FR-22: `other` and the IT families are outside the separately reported AI/ML figure."""
    assert is_ai_ml_family("ml_engineer")
    assert is_ai_ml_family("analyst")
    assert not is_ai_ml_family("other")
    assert not is_ai_ml_family("software_engineer")


def test_snapshot_labels_use_the_it_family_names_and_keep_the_ai_ml_ones() -> None:
    """FR-22: the snapshot words an IT family as the UI does; AI/ML labels are unchanged."""
    for family, label in IT_ROLE_FAMILY_LABELS.items():
        assert display_label(family.value) == label
    assert display_label("ml_engineer") == "ML engineer"
    assert display_label("mlops") == "MLOps"
    assert display_label("other") == "other"
    assert display_label("Python") == "Python"
