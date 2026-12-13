"""FR-24 (AC-24), C59: gaps are not-evidenced skills, tied to ESCO IDs and posting spans."""

from explain_helpers import ESCO, make_job, make_view

from odyssean.domain.job import Skill
from odyssean.explain.explanation import find_span
from odyssean.explain.gaps import (
    UNLINKED,
    EvidenceGraph,
    Gap,
    Requirement,
    analyse_gaps,
    job_requirements,
)
from odyssean.profile.models import ScoringView
from odyssean.reference.loader import EscoRelation, esco_relations

PYTORCH, KUBERNETES, SPARK = (ESCO + x for x in ("pytorch", "kubernetes", "spark"))
HADOOP, PYSPARK, DEEP, DATA_TOOLS = (ESCO + x for x in ("hadoop", "pyspark", "deep", "datatools"))
TEXT = "Must know PyTorch and Spark. Kubernetes is a plus; we also use Foo-Lang."


def _requirements() -> list[Requirement]:
    return [
        Requirement(skill=Skill(label="PyTorch", esco_uri=PYTORCH), severity="essential"),
        Requirement(skill=Skill(label="Kubernetes", esco_uri=KUBERNETES), severity="optional"),
        Requirement(skill=Skill(label="Spark", esco_uri=SPARK), severity="essential"),
    ]


def _rel(source: str, relation: str, target: str) -> EscoRelation:
    return EscoRelation(source_uri=source, relation=relation, target_uri=target, target_label="x")


def _gaps(view: ScoringView, relations: list[EscoRelation] | None = None) -> list[Gap]:
    return analyse_gaps(
        view,
        _requirements(),
        make_job(description_text=TEXT),
        EvidenceGraph.from_relations(relations or []),
    )


def test_spark_essential_kubernetes_optional() -> None:
    """AC-24: PyTorch only gives an essential Spark gap and an optional Kubernetes gap."""
    gaps = _gaps(make_view((("PyTorch", PYTORCH),)))
    assert [(g.label, g.severity, g.esco_id) for g in gaps] == [
        ("Spark", "essential", SPARK),
        ("Kubernetes", "optional", KUBERNETES),
    ]
    spark = gaps[0]
    assert spark.text == "Spark: not evidenced in your CV"
    assert spark.job_evidence is not None
    assert TEXT[spark.job_evidence.start : spark.job_evidence.end] == "Spark"
    assert find_span(TEXT, "Spark") == spark.job_evidence


def test_a_skill_related_through_an_esco_relation_counts_as_evidenced() -> None:
    """AC-24: holding PySpark (narrower than Spark) evidences Spark; Kubernetes stays a gap."""
    relations = [_rel(PYSPARK, "broaderSkill", SPARK)]
    gaps = _gaps(make_view((("PyTorch", PYTORCH), ("PySpark", PYSPARK))), relations)
    assert [g.label for g in gaps] == ["Kubernetes"]


def test_relation_directions() -> None:
    """A narrower held skill evidences a broader requirement, not the other way round."""
    held_broader = make_view((("PyTorch", PYTORCH), ("Spark", SPARK)))
    requirements = [
        Requirement(skill=Skill(label="PySpark", esco_uri=PYSPARK), severity="optional")
    ]
    graph = EvidenceGraph.from_relations([_rel(PYSPARK, "broaderSkill", SPARK)])
    job = make_job(description_text=TEXT)
    assert [g.label for g in analyse_gaps(held_broader, requirements, job, graph)] == ["PySpark"]
    narrower_form = EvidenceGraph.from_relations([_rel(SPARK, "narrowerSkill", PYSPARK)])
    held_narrow = make_view((("PySpark", PYSPARK),))
    spark_req = [Requirement(skill=Skill(label="Spark", esco_uri=SPARK), severity="essential")]
    assert analyse_gaps(held_narrow, spark_req, job, narrower_form) == []


def test_essential_and_optional_links_are_symmetric_but_siblings_are_not() -> None:
    graph = EvidenceGraph.from_relations(
        [
            _rel(SPARK, "hasEssentialSkill", HADOOP),
            _rel(PYSPARK, "broaderSkill", DATA_TOOLS),
            _rel(SPARK, "broaderSkill", DATA_TOOLS),
        ]
    )
    job = make_job(description_text=TEXT)
    need_spark = [Requirement(skill=Skill(label="Spark", esco_uri=SPARK), severity="essential")]
    assert analyse_gaps(make_view((("Hadoop", HADOOP),)), need_spark, job, graph) == []
    # PySpark and Spark share only a parent: a weak link that is not counted as evidence.
    assert [
        g.label for g in analyse_gaps(make_view((("PySpark", PYSPARK),)), need_spark, job, graph)
    ] == ["Spark"]


def test_unlinked_skill_is_marked_unlinked_and_matched_by_label() -> None:
    requirements = [
        Requirement(skill=Skill(label="Foo-Lang"), severity="optional"),
        Requirement(skill=Skill(label="Bar-Lang"), severity="optional"),
    ]
    job = make_job(description_text=TEXT)
    view = make_view((("bar-lang", None),))
    gaps = analyse_gaps(view, requirements, job, EvidenceGraph.from_relations([]))
    assert [(g.label, g.esco_id) for g in gaps] == [("Foo-Lang", UNLINKED)]
    assert gaps[0].job_evidence is not None
    assert gaps[0].job_evidence.quote == "Foo-Lang"


def test_gap_without_a_mention_has_no_span_and_duplicates_collapse() -> None:
    requirements = [
        Requirement(skill=Skill(label="Kafka", esco_uri=ESCO + "kafka"), severity="essential"),
        Requirement(skill=Skill(label="Kafka", esco_uri=ESCO + "kafka"), severity="optional"),
    ]
    gaps = analyse_gaps(make_view(()), requirements, make_job(), EvidenceGraph.from_relations([]))
    assert len(gaps) == 1
    assert gaps[0].severity == "essential"  # the stronger requirement wins
    assert gaps[0].job_evidence is None


def test_job_requirements_treat_posting_skills_as_essential_for_now() -> None:
    reqs = job_requirements(make_job())
    assert {r.severity for r in reqs} == {"essential"}
    assert [r.skill.label for r in reqs] == ["PyTorch", "SQL", "Docker", "Spark"]


def test_the_bundled_relations_load_into_a_graph() -> None:
    graph = EvidenceGraph.from_relations(esco_relations())
    assert graph.evidences(frozenset({SPARK}), SPARK)
    assert not graph.evidences(frozenset(), SPARK)
