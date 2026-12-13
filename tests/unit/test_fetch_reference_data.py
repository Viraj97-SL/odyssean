"""Maintainer script `scripts/fetch_reference_data.py`: pure transforms only (no network)."""

import fetch_reference_data as fetch

ONET_OCCUPATIONS = (
    "O*NET-SOC Code,Title,Description\n"
    "11-1011.00,Chief Executives,Lead.\n"
    "11-3021.00,Computer and Information Systems Managers,Plan.\n"
    '15-2051.00,Data Scientists,"Analyse, model."\n'
)
ONET_SOFTWARE = (
    "O*NET-SOC Code,Title,Workplace Example,Element ID,Element Name,Hot Technology,In Demand\n"
    "11-1011.00,Chief Executives,Zed Tool,2.E.1,Office suite,N,N\n"
    "15-2051.00,Data Scientists,Widget Lib,2.E.6.f,Analytical software,Y,N\n"
    "15-2051.00,Data Scientists,Widget Lib,2.E.6.g,Machine learning software,N,N\n"
    "11-3021.00,Computer Managers,Widget Lib,2.E.6.f,Analytical software,N,Y\n"
)


def test_onet_occupations_keep_only_computing_scope() -> None:
    """FR-12: only SOC 15-xxxx and 11-3021 are bundled, with code and title only."""
    rows = fetch.build_onet_occupations(ONET_OCCUPATIONS)
    assert [r["soc_code"] for r in rows] == ["11-3021.00", "15-2051.00"]
    assert set(rows[0]) == {"soc_code", "title"}


def test_onet_software_is_aggregated_per_example() -> None:
    """FR-12: one row per technology example with merged categories and flags."""
    rows = fetch.build_onet_software(ONET_SOFTWARE)
    assert rows == [
        {
            "example": "Widget Lib",
            "categories": "Analytical software|Machine learning software",
            "hot_technology": "Y",
            "in_demand": "Y",
            "occupation_count": "2",
        }
    ]


def _hit(uri: str, label: str, alts: list[str]) -> dict[str, object]:
    return {
        "uri": uri,
        "preferredLabel": {"en": label, "de": "x"},
        "alternativeLabel": {"en": alts},
        "_links": {"hasSkillType": [{"title": "knowledge"}]},
    }


def test_esco_merge_filters_noise_and_dedupes() -> None:
    """FR-12: hits whose labels do not mention the query are dropped; URIs are unique."""
    hits = [
        ("machine learning", _hit("u1", "machine learning", ["ML"])),
        ("machine learning", _hit("u2", "5S methodology", ["workplace organisation"])),
        ("ML", _hit("u1", "machine learning", ["ML"])),
        ("R", _hit("u3", "R (computer programming)", [])),
        ("R", _hit("u4", "carry out audits", ["rework"])),
    ]
    rows = fetch.merge_esco(hits)
    assert [r["uri"] for r in rows] == ["u1", "u3"]
    assert rows[0]["alt_labels"] == "ML"
    assert rows[0]["skill_type"] == "knowledge"


def test_relation_rows_keep_only_skill_relations() -> None:
    """C43: only skill-to-skill links of an ESCO skill resource become rows, sorted and unique."""
    resource = {
        "uri": "http://data.europa.eu/esco/skill/a",
        "_links": {
            "broaderSkill": [{"uri": "http://data.europa.eu/esco/skill/b", "title": "B"}],
            "hasOptionalSkill": [
                {"uri": "http://data.europa.eu/esco/skill/c", "title": "C"},
                {"uri": "http://data.europa.eu/esco/skill/c", "title": "C"},
            ],
            "isOptionalForOccupation": [{"uri": "http://data.europa.eu/esco/occupation/x"}],
            "hasSkillType": [{"uri": "http://data.europa.eu/esco/skill-type/knowledge"}],
            "broaderHierarchyConcept": [{"uri": "http://data.europa.eu/esco/skill/S"}],
        },
    }
    rows = fetch.relation_rows(resource)
    assert rows == [
        {
            "source_uri": "http://data.europa.eu/esco/skill/a",
            "relation": "broaderSkill",
            "target_uri": "http://data.europa.eu/esco/skill/b",
            "target_label": "B",
        },
        {
            "source_uri": "http://data.europa.eu/esco/skill/a",
            "relation": "hasOptionalSkill",
            "target_uri": "http://data.europa.eu/esco/skill/c",
            "target_label": "C",
        },
    ]


def test_relation_rows_empty_without_links() -> None:
    assert fetch.relation_rows({"uri": "u"}) == []
