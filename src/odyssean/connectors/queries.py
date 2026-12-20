"""Search phrases the keyword-search connectors send, per role scope (SPEC-006 FR-22).

The one place discovery queries are written down. `ai_ml` is the list shipped before SPEC-006;
`it` adds the IT searches after it, so a posting cap or a deadline that cuts a run short costs
the newer searches first. Phrases are deliberately plain so each engine's keyword matching
returns the usual titles.
"""

from __future__ import annotations

from typing import Final

from odyssean.domain.role_scope import RoleScope

# AI/ML-targeted searches, UK-wide. "data engineer" and "data analyst" were dropped: they spent
# quota on non-AI/ML families (T81-yield2).
AI_ML_SEARCH_QUERIES: Final[tuple[str, ...]] = (
    "machine learning engineer",
    "data scientist",
    "AI engineer",
    "research scientist machine learning",
    "MLOps engineer",
    "LLM engineer",
    "generative AI engineer",
    "applied scientist",
    "NLP engineer",
    "computer vision engineer",
    "AI research engineer",
)

# IT searches beyond AI/ML. With the list above, one run stays within half of Adzuna's and
# Reed's daily quota at their page caps (checked by a test), so adding a phrase means dropping
# one or lowering a page cap.
IT_ONLY_SEARCH_QUERIES: Final[tuple[str, ...]] = (
    "software engineer",
    "software developer",
    "network engineer",
    "IT support",
    "IT technician",
    "QA engineer",
    "test engineer",
    "DevOps engineer",
    "site reliability engineer",
    "cloud engineer",
    "security engineer",
    "database administrator",
    "systems administrator",
    "solutions architect",
)
IT_SEARCH_QUERIES: Final[tuple[str, ...]] = (*AI_ML_SEARCH_QUERIES, *IT_ONLY_SEARCH_QUERIES)

# DWP Work Hub is scraped at two requests a minute, so it gets a shorter list.
DWP_AI_ML_QUERIES: Final[tuple[str, ...]] = ("machine learning", "data scientist")
DWP_IT_ONLY_QUERIES: Final[tuple[str, ...]] = (
    "software developer",
    "IT support",
    "network engineer",
    "test engineer",
    "DevOps engineer",
    "cloud engineer",
    "cyber security",
    "database administrator",
    "systems administrator",
    "solutions architect",
)
DWP_IT_QUERIES: Final[tuple[str, ...]] = (*DWP_AI_ML_QUERIES, *DWP_IT_ONLY_QUERIES)

_SEARCH: Final[dict[RoleScope, tuple[str, ...]]] = {
    RoleScope.AI_ML: AI_ML_SEARCH_QUERIES,
    RoleScope.IT: IT_SEARCH_QUERIES,
}
_DWP: Final[dict[RoleScope, tuple[str, ...]]] = {
    RoleScope.AI_ML: DWP_AI_ML_QUERIES,
    RoleScope.IT: DWP_IT_QUERIES,
}


def search_queries(scope: RoleScope) -> tuple[str, ...]:
    """The phrases a keyed search API (Adzuna, Reed) is asked under `scope`."""
    return _SEARCH[scope]


def dwp_queries(scope: RoleScope) -> tuple[str, ...]:
    """The phrases DWP Work Hub is searched for under `scope`."""
    return _DWP[scope]
