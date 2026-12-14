"""SPEC-005 FR-3 (AC-3), T-57: the local, git-ignored, PII-stripped text cache."""

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from odyssean.evals.cache import CacheStatus, PostingText, TextCache, TextCacheError

REPO_ROOT = Path(__file__).resolve().parents[3]
TEXT = "We hire ML engineers. Apply via jane.doe@example.com or call 07700 900123 today."


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_stripped_hash_checked_and_ignored(tmp_path: Path) -> None:
    """FR-3: no PII in the cache, hash checked, tamper refused, and the path is git-ignored."""
    cache = TextCache(tmp_path, "postings")
    cache.add_all([PostingText("job-1", TEXT, _digest(TEXT), truncated=False)])

    raw = cache.path.read_text(encoding="utf-8")
    assert "jane.doe" not in raw
    assert "07700" not in raw
    assert cache.path == tmp_path / "eval" / "postings" / "postings.jsonl"

    found = cache.lookup("job-1", _digest(TEXT))
    assert found.status is CacheStatus.OK
    assert found.text is not None
    assert "jane.doe" not in found.text

    drifted = cache.lookup("job-1", _digest("a newer posting text"))
    assert (drifted.status, drifted.text) == (CacheStatus.DRIFTED, None)
    assert cache.lookup("job-2", _digest(TEXT)).status is CacheStatus.MISSING

    entry = json.loads(raw.splitlines()[0])
    entry["text"] = entry["text"] + " Pay is great."
    cache.path.write_text(json.dumps(entry) + "\n", encoding="utf-8")
    tampered = cache.lookup("job-1", _digest(TEXT))
    assert (tampered.status, tampered.text) == (CacheStatus.TAMPERED, None)

    ignored = REPO_ROOT / "data" / "local" / "eval" / "postings" / "postings.jsonl"
    elsewhere = REPO_ROOT / "somewhere" / "eval" / "pairs" / "postings.jsonl"
    for path in (ignored, elsewhere):
        result = subprocess.run(  # noqa: S603
            ["git", "check-ignore", "-q", str(path)],  # noqa: S607
            cwd=REPO_ROOT,
            check=False,
        )
        assert result.returncode == 0, path


def test_display_strips_again(tmp_path: Path) -> None:
    """FR-3: text is passed through the PII stripper again at display time."""
    cache = TextCache(tmp_path, "postings")
    cache.add_all([PostingText("job-1", "Plain text.", _digest("Plain text."), truncated=False)])
    entry = json.loads(cache.path.read_text(encoding="utf-8"))
    entry["text"] = "Plain text. contact x.y@example.org"
    entry["text_sha256"] = _digest(entry["text"])  # a consistent entry that still holds PII
    cache.path.write_text(json.dumps(entry) + "\n", encoding="utf-8")
    shown = cache.lookup("job-1", _digest("Plain text."))
    assert shown.text is not None
    assert "x.y@example.org" not in shown.text


def test_a_posting_that_does_not_match_its_hash_is_not_cached(tmp_path: Path) -> None:
    """FR-3: an untruncated text whose hash differs from description_hash is refused."""
    cache = TextCache(tmp_path, "postings")
    with pytest.raises(TextCacheError):
        cache.add_all([PostingText("job-1", "text", _digest("other"), truncated=False)])
    cache.add_all([PostingText("job-2", "text", _digest("other"), truncated=True)])  # capped
    assert cache.lookup("job-2", _digest("other")).status is CacheStatus.OK
