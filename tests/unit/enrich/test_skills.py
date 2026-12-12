"""FR-26 (AC-26): skills from ESCO plus a curated AI/ML alias lexicon, matched alias recorded."""

import json
import shutil
import time
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from atalanta.domain.job import Skill
from atalanta.enrich.skills import MAX_SCAN_CHARS, extract_skills
from atalanta.reference.loader import DATA_DIR, ReferenceDataError, esco_skills
from atalanta.reference.skills import LEXICON_NAME, alias_tokens, load_skill_lexicon


def _labels(text: str) -> list[str]:
    return [skill.label for skill in extract_skills(text)]


def test_ac26_pytorch_and_langgraph_with_matched_alias() -> None:
    """AC-26: PyTorch and LangGraph both appear as canonical labels, each with its alias."""
    skills = extract_skills("We use PyTorch and LangGraph for agent workflows.")
    by_label = {skill.label: skill for skill in skills}
    assert by_label["PyTorch"].alias == "pytorch"
    assert by_label["LangGraph"].alias == "langgraph"
    assert by_label["PyTorch"].esco_uri is None


@pytest.mark.parametrize(
    ("text", "label"),
    [
        ("Experience with PyTorch", "PyTorch"),
        ("Building LangChain applications", "LangChain"),
        ("production RAG pipelines", "Retrieval-augmented generation"),
        ("retrieval-augmented generation systems", "Retrieval-augmented generation"),
        ("serving with vLLM", "vLLM"),
        ("Serve models using Ollama or llama.cpp", "llama.cpp"),
        ("LLMs and generative AI", "Large language models"),
        ("fine-tuning with LoRA", "LoRA and PEFT"),
        ("pgvector, Pinecone or Qdrant", "Qdrant"),
        ("agentic AI systems and tool calling", "AI agents"),
        ("Model Context Protocol servers", "Model Context Protocol"),
        ("tracking in MLflow", "MLflow"),
        ("pipelines on Kubeflow", "Kubeflow"),
        ("experiment tracking with Weights & Biases", "Weights & Biases"),
        ("MLOps best practice", "MLOps"),
        ("Deploy on Amazon SageMaker", "Amazon SageMaker"),
        ("Vertex AI pipelines", "Vertex AI"),
        ("Azure Machine Learning", "Azure Machine Learning"),
        ("Experience with AWS, Azure or GCP", "AWS"),
        ("Experience with AWS, Azure or GCP", "Azure"),
        ("Experience with AWS, Azure or GCP", "Google Cloud"),
        ("Databricks and Snowflake", "Databricks"),
        ("Hugging Face Transformers", "Hugging Face"),
        ("scikit-learn, XGBoost, pandas", "scikit-learn"),
        ("Python 3 and SQL", "Python"),
        ("C++ and C#", "C++"),
        ("Node.js services", "JavaScript"),
        (".NET developers", ".NET"),
        ("CI/CD with GitHub Actions", "CI/CD"),
        ("A/B testing and experimentation", "A/B testing"),
        ("Docker and Kubernetes", "Kubernetes"),
        ("natural language processing", "Natural language processing"),
        ("Strong NLP background", "Natural language processing"),
    ],
)
def test_modern_terms_are_found(text: str, label: str) -> None:
    """FR-26: PyTorch, LangChain, RAG, vLLM, MLOps tools and the major clouds are covered."""
    assert label in _labels(text)


def test_esco_links_come_from_the_bundled_extract() -> None:
    """FR-26: a curated skill with an ESCO concept carries its ESCO URI."""
    python = next(s for s in extract_skills("We use Python daily") if s.label == "Python")
    assert python.esco_uri in {s.uri for s in esco_skills()}


def test_esco_only_skills_are_matched_by_preferred_label() -> None:
    """FR-26: ESCO knowledge skills outside the curated list still match, with their URI."""
    skills = extract_skills("Experience of Waterfall development and cyber security.")
    labels = {s.label: s for s in skills}
    assert labels["Waterfall development"].alias == "Waterfall development"
    assert labels["Waterfall development"].esco_uri is not None


def test_noisy_esco_labels_are_excluded() -> None:
    """FR-26: generic ESCO words such as 'database' or 'algorithms' do not count as skills."""
    assert _labels("We use a database with algorithms and mathematics") == []


@pytest.mark.parametrize(
    "text",
    [
        "R&D tax credits and rag cloth",
        "Spark joy; we go to market with a ray of hope",
        "Our office; the julia sisters; rust on old pipes",
        "Visit example.net for details",
        "Competitive salary and great benefits",
        "",
    ],
)
def test_ambiguous_words_do_not_match(text: str) -> None:
    """FR-26: ambiguous words only match in their technical form."""
    assert _labels(text) == []


def test_cased_alias_needs_exact_case() -> None:
    """FR-26: 'RAG' is a skill, the word 'rag' is not."""
    assert "Retrieval-augmented generation" in _labels("Experience with RAG")
    assert "Retrieval-augmented generation" not in _labels("an old rag")


def test_longest_alias_wins_and_each_skill_appears_once() -> None:
    """FR-26: 'Apache Spark' beats shorter overlaps; repeated mentions give one entry, in order."""
    skills = extract_skills("PyTorch, Apache Spark, pytorch again, PySpark and torch")
    assert [s.label for s in skills] == ["PyTorch", "Apache Spark"]
    assert skills[0].alias == "pytorch"


def test_extraction_is_deterministic() -> None:
    """FR-26: the same text always gives the same list."""
    text = "PyTorch, LangGraph, AWS, vLLM, Docker, SQL"
    assert extract_skills(text) == extract_skills(text)


def test_scan_is_bounded_and_fast() -> None:
    """NFR-2: only the first MAX_SCAN_CHARS are scanned and hostile text stays fast."""
    far = "x " * MAX_SCAN_CHARS + "PyTorch"
    assert extract_skills(far) == []
    start = time.perf_counter()
    extract_skills("c++ " * 100_000 + "a/b " * 100_000 + "." * 100_000)
    assert time.perf_counter() - start < 5.0


@given(st.text(max_size=300))
def test_total_and_only_known_labels(text: str) -> None:
    """FR-26 property: never raises, and every label comes from the lexicon or ESCO."""
    lexicon = load_skill_lexicon()
    known = {s.label for s in lexicon.skills.values()} | {s.preferred_label for s in esco_skills()}
    assert all(isinstance(s, Skill) and s.label in known for s in extract_skills(text))


# ---- lexicon data file -------------------------------------------------------------------------


def _raw() -> dict[str, object]:
    loaded = json.loads((DATA_DIR / LEXICON_NAME).read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def test_every_alias_maps_to_a_known_skill_id() -> None:
    """FR-26: aliases and cased aliases point at ids that exist in `skills`."""
    raw = _raw()
    skill_ids = set(raw["skills"])  # type: ignore[call-overload]
    for table in ("aliases", "cased_aliases"):
        mapping: dict[str, str] = raw[table]  # type: ignore[assignment]
        unknown = {alias: sid for alias, sid in mapping.items() if sid not in skill_ids}
        assert unknown == {}, f"{table} point at unknown skill ids"
    used = set(raw["aliases"].values()) | set(raw["cased_aliases"].values())  # type: ignore[attr-defined]
    assert skill_ids <= used, "every skill needs at least one alias"


def test_lexicon_is_versioned_and_consistent() -> None:
    """FR-26: version present; ESCO URIs exist in the bundled extract; no alias is ambiguous."""
    lexicon = load_skill_lexicon()
    assert lexicon.version
    esco_uris = {s.uri for s in esco_skills()}
    assert all(s.esco_uri in esco_uris for s in lexicon.skills.values() if s.esco_uri)
    keys = [alias_tokens(a) for a in lexicon.aliases]
    assert len(keys) == len(set(keys)), "two aliases normalise to the same words"
    assert not set(keys) & {alias_tokens(a) for a in lexicon.cased_aliases}


def test_loader_rejects_alias_with_unknown_skill_id(tmp_path: Path) -> None:
    """FR-26: a typo in an alias target fails loudly instead of dropping the skill."""
    data = tmp_path / "data"
    shutil.copytree(DATA_DIR, data)
    raw = _raw()
    raw["aliases"]["newterm"] = "no-such-skill"  # type: ignore[index]
    (data / LEXICON_NAME).write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ReferenceDataError, match="no-such-skill"):
        load_skill_lexicon(data)


def test_loader_rejects_ambiguous_alias(tmp_path: Path) -> None:
    """FR-26: the same words mapped to two different skills are rejected."""
    data = tmp_path / "data"
    shutil.copytree(DATA_DIR, data)
    raw = _raw()
    raw["aliases"]["PYTORCH"] = "tensorflow"  # type: ignore[index]
    (data / LEXICON_NAME).write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ReferenceDataError, match="PYTORCH"):
        load_skill_lexicon(data)


def test_loader_rejects_unknown_esco_uri(tmp_path: Path) -> None:
    """FR-26: an ESCO link that is not in the bundled extract is rejected."""
    data = tmp_path / "data"
    shutil.copytree(DATA_DIR, data)
    raw = _raw()
    raw["skills"]["python"]["esco_uri"] = "http://data.europa.eu/esco/skill/none"  # type: ignore[index]
    (data / LEXICON_NAME).write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ReferenceDataError, match="esco"):
        load_skill_lexicon(data)
