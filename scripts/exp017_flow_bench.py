"""EXP-017 measurement: hand-written vs LangGraph ApplyFlow (lines, latency, install weight).

Run: uv run python scripts/exp017_flow_bench.py   (needs the apply-langgraph extra).
Synthetic data only; a throwaway SQLite store per run.
"""

from __future__ import annotations

import statistics
import sys
import tempfile
import time
from collections.abc import Callable
from importlib import metadata
from pathlib import Path

from odyssean.apply.audit import AuditLog
from odyssean.apply.flow.handwritten import HandWrittenFlow
from odyssean.apply.flow.machine import State
from odyssean.apply.flow.protocol import ApplyFlow, NewApplication
from odyssean.apply.store.migrate import open_apply_store
from odyssean.config.settings import Settings

RUNS = 50
FLOW_DIR = Path(__file__).resolve().parent.parent / "src" / "odyssean" / "apply" / "flow"
CHAIN = (
    "langgraph", "langgraph-checkpoint", "langgraph-prebuilt", "langgraph-sdk", "langchain-core",
    "langchain-protocol", "langsmith", "jsonpatch", "jsonpointer", "ormsgpack", "requests-toolbelt",
    "uuid-utils", "xxhash", "zstandard", "meteorjson",
)  # fmt: skip


def loc(path: Path) -> int:
    """Non-blank, non-comment, non-docstring-only-line count (rough but equal for both)."""
    lines = [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines()]
    return sum(1 for ln in lines if ln and not ln.startswith(("#", '"""')))


def one_run(make: Callable[..., ApplyFlow]) -> float:
    with tempfile.TemporaryDirectory() as tmp:
        engine = open_apply_store(Settings(_env_file=None, data_dir=Path(tmp) / "data"))
        flow = make(engine, AuditLog(engine))
        app = NewApplication("a1", "j1", "Northwind Analytics", "greenhouse", "greenhouse")
        start = time.perf_counter()
        flow.start(app)
        flow.request_approval("a1")
        flow.approve("a1", "h" * 64)
        flow.open_browser("a1")
        flow.begin_fill("a1")
        flow.record_filled("a1", ["first_name", "email"])
        flow.finish_fill("a1")
        flow.conclude("a1", State.CONFIRMED, "synthetic")
        elapsed = time.perf_counter() - start
        engine.dispose()
        return elapsed * 1000


def installed_kib() -> int:
    total = 0
    for name in CHAIN:
        try:
            files = metadata.files(name) or []
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue
        total += sum(Path(str(dist.locate_file(f))).stat().st_size for f in files if f.hash)
    return total // 1024


def main() -> None:
    from odyssean.apply.flow.langgraph_flow import LangGraphFlow

    for label, cls, file in (
        ("handwritten", HandWrittenFlow, "handwritten.py"),
        ("langgraph", LangGraphFlow, "langgraph_flow.py"),
    ):
        one_run(cls)  # warm-up
        times = [one_run(cls) for _ in range(RUNS)]
        sys.stdout.write(
            f"{label}: loc={loc(FLOW_DIR / file)} "
            f"median_ms={statistics.median(times):.2f} "
            f"p95_ms={sorted(times)[int(RUNS * 0.95)]:.2f}\n"
        )
    sys.stdout.write(f"langgraph chain installed_kib={installed_kib()}\n")


if __name__ == "__main__":
    main()
