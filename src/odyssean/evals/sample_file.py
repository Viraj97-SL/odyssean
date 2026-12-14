"""The local sample file: which items a labelling set holds (SPEC-005 FR-1, FR-7).

Written by `eval sample` to `data_dir/eval/<set>/sample.json` (git-ignored), read by the labelling
service. It holds ids and description hashes in the order to present them. It holds no label, no
stratum, no cluster id and no score. `repeats` are items to show a second time, later, so the
maintainer's own consistency can be measured.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from odyssean.domain.errors import OdysseanError

SAMPLE_NAME: Final = "sample.json"
LOCAL_DIRNAME: Final = "eval"


class SampleMissingError(OdysseanError):
    """No sample for this set yet: run `odyssean eval sample` first."""


class SampleItem(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    item_id: str = Field(min_length=1)
    job_ids: tuple[str, ...] = Field(min_length=1, max_length=2)
    description_hashes: tuple[str, ...] = Field(min_length=1, max_length=2)
    persona_id: str | None = None


class SampleFile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    set_name: str
    seed: int
    corpus_id: str
    items: tuple[SampleItem, ...]
    repeats: tuple[str, ...] = ()
    arms_used: tuple[str, ...] = ()


def set_dir(data_dir: Path, set_name: str) -> Path:
    return data_dir / LOCAL_DIRNAME / set_name


def write_sample(data_dir: Path, sample: SampleFile) -> Path:
    path = set_dir(data_dir, sample.set_name) / SAMPLE_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(sample.model_dump_json(indent=1), encoding="utf-8", newline="\n")
    return path


def read_sample(data_dir: Path, set_name: str) -> SampleFile:
    path = set_dir(data_dir, set_name) / SAMPLE_NAME
    if not path.is_file():
        raise SampleMissingError(f"no sample for '{set_name}': run `odyssean eval sample` first")
    return SampleFile.model_validate_json(path.read_text(encoding="utf-8"))
