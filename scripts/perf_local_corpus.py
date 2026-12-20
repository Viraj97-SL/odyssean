"""Wall-clock and peak memory of the ingest-free stages on a local corpus (no LLM, no network).

Stages, each in a fresh process so its peak memory is its own: `normalise` (rebuild the clean
layer from raw), `dedup`, `enrich` (rules), `snapshot` (build the weekly snapshot and store its
aggregates) and `bm25` (index the open canonical jobs, then time one query per sampled posting).
Every repetition works on a fresh copy of the database, so the source file is never written.

    uv run --extra ml python scripts/perf_local_corpus.py --week 2026-W51 \
        --out docs/evals/perf/local-corpus.json

The result file holds the machine description, the corpus size and, per stage, the median over
the repetitions with every repetition listed. Query texts are the title and first words of
sampled postings, not CVs, so the BM25 latency shows the index and not CV length.
"""

from __future__ import annotations

import argparse
import json
import platform
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Final

STAGES: Final = ("normalise", "dedup", "enrich", "snapshot", "bm25")
QUERY_COUNT: Final = 200
QUERY_WORDS: Final = 60
QUERY_SEED: Final = 20261219
MIB: Final = 1024 * 1024


def peak_rss_mb() -> float:
    """Peak resident (working) set of this process in MiB."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = Counters()
        counters.cb = ctypes.sizeof(Counters)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        if not psapi.GetProcessMemoryInfo(
            kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb
        ):
            raise OSError(ctypes.get_last_error(), "GetProcessMemoryInfo failed")
        return float(counters.PeakWorkingSetSize) / MIB
    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / MIB if sys.platform == "darwin" else peak / 1024


def _settings(db: Path, data_dir: Path) -> Any:
    from pydantic import SecretStr

    from odyssean.config.settings import Settings

    return Settings(
        _env_file=None, data_dir=data_dir, database_url=SecretStr(f"sqlite:///{db.as_posix()}")
    )


def _stage_normalise(conn: Any, settings: Any) -> dict[str, Any]:
    from odyssean.normalise.store import rebuild_clean_from_raw
    from odyssean.storage.layers import Layer, clear_layer

    clear_layer(conn, Layer.CLEAN)
    rebuild_clean_from_raw(conn, description_max_chars=settings.description_max_chars)
    return {}


def _stage_dedup(conn: Any, settings: Any) -> dict[str, Any]:
    from odyssean.dedup.audit import run_dedup

    return {"merged": run_dedup(conn, settings.dedup).merged}


def _stage_enrich(conn: Any, settings: Any) -> dict[str, Any]:
    from odyssean.enrich.stage import enrich_pending

    enrich_pending(conn, settings.salary)
    return {}


def _timed_in_transaction(db: Path, work: Any) -> dict[str, Any]:
    from odyssean.storage.engine import create_db_engine

    settings = _settings(db, db.parent)
    engine = create_db_engine(settings)
    before = peak_rss_mb()
    with engine.begin() as conn:
        start = time.perf_counter()
        extra = work(conn, settings)
        seconds = time.perf_counter() - start
    engine.dispose()
    return {"seconds": seconds, "peak_rss_mb_before": before, **extra}


def _stage_snapshot(db: Path, week: str) -> dict[str, Any]:
    from odyssean.cli.weekly import build_snapshot
    from odyssean.snapshot.suppression import resolve_min_cell
    from odyssean.storage.engine import create_db_engine

    settings = _settings(db, db.parent)
    engine = create_db_engine(settings)
    before = peak_rss_mb()
    start = time.perf_counter()
    build_snapshot(
        settings, engine, week=week, min_cell=resolve_min_cell(None), out_dir=db.parent / "snap"
    )
    seconds = time.perf_counter() - start
    engine.dispose()
    return {"seconds": seconds, "peak_rss_mb_before": before}


def _percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, min(len(ordered) - 1, round(q / 100 * len(ordered) + 0.5) - 1))]


def _stage_bm25(db: Path) -> dict[str, Any]:
    from odyssean.match.bm25 import build_job_index
    from odyssean.match.candidates import load_jobs
    from odyssean.match.filters import HardFilters, apply_filters
    from odyssean.storage.engine import create_db_engine

    engine = create_db_engine(_settings(db, db.parent))
    before = peak_rss_mb()
    load_start = time.perf_counter()
    with engine.connect() as conn:
        kept = apply_filters(conn, HardFilters()).kept_ids
        jobs = load_jobs(conn, kept)
    load_seconds = time.perf_counter() - load_start
    build_start = time.perf_counter()
    index = build_job_index(jobs)
    build_seconds = time.perf_counter() - build_start
    sample = random.Random(QUERY_SEED).sample(jobs, min(QUERY_COUNT, len(jobs)))  # noqa: S311
    queries = [f"{j.title} {' '.join(j.description_text.split()[:QUERY_WORDS])}" for j in sample]
    millis: list[float] = []
    for query in queries:
        tick = time.perf_counter()
        index.search(query, 50)
        millis.append((time.perf_counter() - tick) * 1000)
    engine.dispose()
    return {
        "seconds": build_seconds,
        "peak_rss_mb_before": before,
        "jobs_indexed": len(jobs),
        "load_jobs_seconds": load_seconds,
        "queries": len(queries),
        "query_ms_p50": _percentile(millis, 50),
        "query_ms_p95": _percentile(millis, 95),
        "query_ms_max": max(millis),
    }


def run_stage(stage: str, db: Path, week: str) -> dict[str, Any]:
    """Run one stage in this process and return its measurements as a dict."""
    steps = {"normalise": _stage_normalise, "dedup": _stage_dedup, "enrich": _stage_enrich}
    if stage in steps:
        result = _timed_in_transaction(db, steps[stage])
    elif stage == "snapshot":
        result = _stage_snapshot(db, week)
    else:
        result = _stage_bm25(db)
    return {"stage": stage, **result, "peak_rss_mb": peak_rss_mb()}


def _child(stage: str, db: Path, week: str) -> dict[str, Any]:
    done = subprocess.run(  # noqa: S603 - this script, fixed argv
        [sys.executable, str(Path(__file__)), "--stage", stage, "--db", str(db), "--week", week],
        capture_output=True,
        text=True,
        check=False,
    )
    lines = [ln for ln in done.stdout.splitlines() if ln.startswith("{")]
    if done.returncode != 0 or not lines:
        raise SystemExit(f"stage {stage} failed ({done.returncode}): {done.stderr[-600:]}")
    result: dict[str, Any] = json.loads(lines[-1])
    return result


def _summary(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Median of every numeric field across repetitions; the repetitions are kept as well."""
    keys = [k for k, v in runs[0].items() if isinstance(v, int | float) and k != "stage"]
    return {
        "median": {k: round(statistics.median(r[k] for r in runs), 3) for k in keys},
        "repetitions": runs,
    }


def _machine() -> dict[str, Any]:
    import os

    return {
        "os": platform.platform(),
        "python": platform.python_version(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "logical_cpus": os.cpu_count(),
    }


def measure(source: Path, week: str, repeats: int) -> dict[str, Any]:
    stages: dict[str, list[dict[str, Any]]] = {s: [] for s in STAGES}
    for _ in range(repeats):
        with tempfile.TemporaryDirectory(prefix="odyssean-perf-corpus-") as tmp:
            copy = Path(tmp) / "corpus.db"
            shutil.copyfile(source, copy)
            for stage in STAGES:
                stages[stage].append(_child(stage, copy, week))
    return {
        "machine": _machine(),
        "corpus_db_mib": round(source.stat().st_size / MIB, 1),
        "repetitions": repeats,
        "week": week,
        "stages": {s: _summary(r) for s, r in stages.items()},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data/local/odyssean.db"))
    parser.add_argument("--week", default="2026-W51")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--stage", choices=STAGES, help="internal: run one stage and print JSON")
    args = parser.parse_args()
    if args.stage:
        print(json.dumps(run_stage(args.stage, args.db, args.week)))  # noqa: T201
        return
    report = measure(args.db, args.week, args.repeats)
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8", newline="\n")
    print(text)  # noqa: T201


if __name__ == "__main__":
    main()
