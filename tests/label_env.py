"""Helpers shared by the labelling tests: a data dir with a sample, cached texts, a rubric."""

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from odyssean.evals.cache import PostingText, TextCache
from odyssean.evals.sample_file import SampleFile, SampleItem, write_sample


@dataclass(frozen=True)
class LabelEnv:
    data_dir: Path
    rubric: Path
    set_name: str
    item_ids: tuple[str, ...]


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write_rubric(path: Path, *, approved: bool = True, version: str = "rubric-test") -> Path:
    status = "approved" if approved else "draft"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# Rubric\n\nVersion: {version}\nStatus: {status}\n", encoding="utf-8")
    return path


MakeEnv = Callable[..., LabelEnv]


def env_factory(tmp_path: Path) -> MakeEnv:
    def build(
        set_name: str = "postings",
        count: int = 3,
        repeats: tuple[str, ...] = (),
        approved: bool = True,
    ) -> LabelEnv:
        data_dir = tmp_path / "data"
        cache = TextCache(data_dir, set_name)
        items: list[SampleItem] = []
        postings: list[PostingText] = []
        per_item = 2 if set_name == "pairs" else 1
        for index in range(count):
            ids = tuple(f"job-{index}-{n}" for n in range(per_item))
            texts = tuple(f"Synthetic posting number {index}-{n}." for n in range(per_item))
            postings += [
                PostingText(i, t, digest(t), truncated=False)
                for i, t in zip(ids, texts, strict=True)
            ]
            persona = "persona-ml-junior" if set_name == "relevance" else None
            items.append(
                SampleItem(
                    item_id=f"item-{index}",
                    job_ids=ids,
                    description_hashes=tuple(digest(t) for t in texts),
                    persona_id=persona,
                )
            )
        cache.add_all(postings)
        write_sample(
            data_dir,
            SampleFile(
                set_name=set_name, seed=1, corpus_id="c" * 64, items=tuple(items), repeats=repeats
            ),
        )
        rubric = write_rubric(tmp_path / "rubric.md", approved=approved)
        return LabelEnv(data_dir, rubric, set_name, tuple(i.item_id for i in items))

    return build
