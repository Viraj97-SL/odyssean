"""Role scope: the role families discovery, the role filter and the snapshot cover (SPEC-006 FR-22).

`ai_ml` is the scope the toolkit had before SPEC-006: the original eight-value taxonomy, where
every IT family reads as `other`. `it` is the widened scope, "UK IT and AI/ML": every family the
classifier assigns. This module also holds the reader-facing name of each family, so the UI and
the snapshot word a family the same way.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final

from odyssean.domain.errors import OdysseanError
from odyssean.domain.job import AI_ML_ROLE_FAMILIES, AI_ML_TAXONOMY, RoleFamily, to_ai_ml_taxonomy


class RoleScope(StrEnum):
    AI_ML = "ai_ml"
    IT = "it"


class RoleFamilyNotInScopeError(OdysseanError):
    """A role filter named a family the configured scope does not offer."""


# SPEC-006 section 12: a new config key defaults to the behaviour before the spec.
DEFAULT_ROLE_SCOPE: Final = RoleScope.IT  # the owner's choice (SPEC-006 FR-22)
# SPEC-006 A4: the weekly snapshot keeps its AI/ML series unless its own setting widens it.
DEFAULT_SNAPSHOT_ROLE_SCOPE: Final = RoleScope.AI_ML

SCOPE_PHRASES: Final[dict[RoleScope, str]] = {
    RoleScope.AI_ML: "UK AI/ML",
    RoleScope.IT: "UK IT and AI/ML",
}
# The same scope inside a sentence ("open UK AI and ML roles").
SCOPE_PROSE: Final[dict[RoleScope, str]] = {
    RoleScope.AI_ML: "UK AI and ML",
    RoleScope.IT: "UK IT and AI/ML",
}

AI_ML_ROLE_FAMILY_LABELS: Final[dict[RoleFamily, str]] = {
    RoleFamily.ML_ENGINEER: "ML engineer",
    RoleFamily.DATA_SCIENTIST: "Data scientist",
    RoleFamily.AI_ENGINEER: "AI engineer",
    RoleFamily.DATA_ENGINEER: "Data engineer",
    RoleFamily.RESEARCH: "Research",
    RoleFamily.MLOPS: "MLOps",
    RoleFamily.ANALYST: "Analyst",
}
IT_ROLE_FAMILY_LABELS: Final[dict[RoleFamily, str]] = {
    RoleFamily.SOFTWARE_ENGINEER: "Software engineer",
    RoleFamily.FRONTEND_ENGINEER: "Frontend engineer",
    RoleFamily.BACKEND_ENGINEER: "Backend / full-stack engineer",
    RoleFamily.MOBILE_ENGINEER: "Mobile engineer",
    RoleFamily.DEVOPS_SRE: "DevOps / SRE / platform",
    RoleFamily.CLOUD_INFRASTRUCTURE: "Cloud / infrastructure",
    RoleFamily.NETWORK_ENGINEER: "Network engineer",
    RoleFamily.SECURITY_ENGINEER: "Security engineer",
    RoleFamily.QA_TEST_ENGINEER: "QA / test engineer",
    RoleFamily.IT_SUPPORT: "IT support / technician",
    RoleFamily.SYSTEMS_ADMINISTRATOR: "Systems administrator",
    RoleFamily.DATABASE_ADMINISTRATOR: "Database administrator",
    RoleFamily.SOLUTIONS_ARCHITECT: "Solutions / enterprise architect",
    RoleFamily.TECHNICAL_MANAGER: "Product / project / delivery manager",
    RoleFamily.UX_UI_DESIGNER: "UX / UI designer",
}
ROLE_FAMILY_LABELS: Final[dict[RoleFamily, str]] = {
    **AI_ML_ROLE_FAMILY_LABELS,
    **IT_ROLE_FAMILY_LABELS,
    RoleFamily.OTHER: "Other",
}


def role_family_label(family: RoleFamily) -> str:
    """The reader-facing name of a role family."""
    return ROLE_FAMILY_LABELS[family]


def families_in_scope(scope: RoleScope) -> tuple[RoleFamily, ...]:
    """The families a scope tells apart, `other` last."""
    if scope is RoleScope.AI_ML:
        return AI_ML_TAXONOMY
    return (*(f for f in RoleFamily if f is not RoleFamily.OTHER), RoleFamily.OTHER)


def family_in_scope(family: RoleFamily, scope: RoleScope) -> RoleFamily:
    """`family` as the scope reads it: under `ai_ml` an IT family is `other`."""
    return to_ai_ml_taxonomy(family) if scope is RoleScope.AI_ML else family


def offered_family(value: str, scope: RoleScope) -> RoleFamily:
    """The family a role filter names; raises `RoleFamilyNotInScopeError` if it is not offered."""
    offered = {family.value: family for family in families_in_scope(scope)}
    if value not in offered:
        raise RoleFamilyNotInScopeError(
            f"that role family is not one of the {len(offered)} offered under the "
            f"`{scope.value}` role scope"
        )
    return offered[value]


def stored_family_in_scope(value: str, scope: RoleScope) -> str:
    """The same for a stored column value; a value that is no known family is left alone."""
    try:
        return family_in_scope(RoleFamily(value), scope).value
    except ValueError:
        return value


def is_ai_ml_family(value: str) -> bool:
    """True for a stored value that names one of the AI/ML families (not `other`)."""
    return value in {family.value for family in AI_ML_ROLE_FAMILIES}
