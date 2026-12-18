"""Options shared by the per-experiment runners behind `odyssean eval run` (FR-15)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from odyssean.evals.manifest import RunManifest, collect_manifest
from odyssean.evals.retrieval_runner import ManifestFactory

EXP_DIR: Final = Path("docs") / "experiments"


@dataclass(frozen=True)
class RunOptions:
    """The parsed command line of one `eval run`."""

    experiment: str
    data_file: Path  # the local, text-bearing input (pair set, posting set)
    from_labels: str | None
    evals_root: Path
    build_only: bool
    arm: str
    recordings: Path
    repo: Path
    seed: int
    resamples: int
    live: bool
    approve_usd: float | None


def manifest_factory(
    opts: RunOptions,
    *,
    arm: str,
    data_hashes: dict[str, str],
    command: str,
    run_settings: dict[str, str | int | None] | None = None,
) -> ManifestFactory:
    """A factory of manifests for `arm`; the EXP document must be committed."""

    def make(models: dict[str, str], prompt_hashes: dict[str, str]) -> RunManifest:
        return collect_manifest(
            repo_root=opts.repo,
            exp_doc=opts.repo / EXP_DIR / f"{opts.experiment}.md",
            experiment=opts.experiment,
            arm=arm,
            seeds={"bootstrap": opts.seed},
            data_hashes=dict(data_hashes),
            models=models,
            prompt_hashes=prompt_hashes,
            command=command,
            run_settings=run_settings,
        )

    return make
