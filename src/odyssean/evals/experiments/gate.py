"""`eval gate`: rerun the frozen AI metrics from recordings and fail on a regression (FR-54).

A baseline entry names a replay runner, the prompt file hashes and model ids its recordings were
made with, and each metric's frozen value and kind. The gate fails when

- a metric falls below its baseline by more than the tolerance of its kind (`gates.toml`);
- the runner reports a prompt hash or model id that differs from the frozen one, which means the
  recordings and baselines were not refreshed (T-66);
- a recording is missing (a replay miss is a failure, never a skip);
- a runner or a tolerance for a metric kind is missing (nothing is skipped silently).

With no frozen baselines it passes and says so: it never invents a baseline. Replay runs with
sockets disabled (NFR-9); a runner holds no provider client.
"""

from __future__ import annotations

import json
import socket
import tomllib
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Literal, NoReturn
from unittest.mock import patch

from pydantic import BaseModel, ConfigDict, ValidationError

from odyssean.domain.errors import OdysseanError
from odyssean.evals.gate_lock import gates_hash, read_lock
from odyssean.llm.recording import RecordingMissError

FindingKind = Literal["metric", "prompt", "model", "recording", "runner", "tolerance", "lock"]
EPSILON: Final = 1e-9
DEFAULT_BASELINES: Final = Path("docs/evals/frozen/baselines.json")
DEFAULT_GATES: Final = Path("docs/evals/gates.toml")
DEFAULT_LOCK: Final = Path("docs/evals/gates.lock")


class GateConfigError(OdysseanError):
    """The baselines or tolerances file is unreadable or malformed."""


class NetworkDisabledError(RuntimeError):
    """A network call was attempted while the gate was replaying."""


class MetricBaseline(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: str
    baseline: float


class BaselineEntry(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    runner: str
    prompt_hashes: dict[str, str]
    models: dict[str, str]
    metrics: dict[str, MetricBaseline]


class Baselines(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: int
    entries: list[BaselineEntry]


@dataclass(frozen=True)
class ReplayResult:
    """What a runner measured from recordings, and what it measured them with."""

    values: Mapping[str, float]
    prompt_hashes: Mapping[str, str]  # the live prompt files' hashes
    models: Mapping[str, str]  # the model ids currently configured


ReplayRunner = Callable[[], ReplayResult]
REPLAY_RUNNERS: dict[str, ReplayRunner] = {}  # filled when a frozen experiment registers its runner


@dataclass(frozen=True)
class Finding:
    kind: FindingKind
    subject: str
    message: str


@dataclass(frozen=True)
class GateReport:
    findings: list[Finding] = field(default_factory=list)
    checked: int = 0
    frozen: bool = True

    @property
    def ok(self) -> bool:
        return not self.findings


def _refuse(*_args: Any, **_kwargs: Any) -> NoReturn:
    raise NetworkDisabledError("the eval gate replays offline; network access is disabled")


@contextmanager
def sockets_disabled() -> Iterator[None]:
    """Make every socket connect and name lookup raise while the gate replays."""
    with (
        patch.object(socket.socket, "connect", _refuse),
        patch.object(socket.socket, "connect_ex", _refuse),
        patch.object(socket, "create_connection", _refuse),
        patch.object(socket, "getaddrinfo", _refuse),
    ):
        yield


def load_baselines(path: Path) -> Baselines | None:
    """The frozen baselines, or None when the file does not exist yet."""
    if not path.is_file():
        return None
    try:
        return Baselines.model_validate(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, ValidationError) as exc:
        raise GateConfigError(f"cannot read the frozen baselines {path.name}: {exc}") from exc


def load_tolerances(path: Path) -> dict[str, float]:
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
        return {str(k): float(v) for k, v in raw["tolerance"].items()}
    except (OSError, KeyError, ValueError) as exc:
        raise GateConfigError(f"cannot read the gate tolerances {path.name}: {exc}") from exc


def _diff(
    kind: FindingKind, entry: str, frozen: Mapping[str, str], now: Mapping[str, str]
) -> list[Finding]:
    found: list[Finding] = []
    for name in sorted(set(frozen) | set(now)):
        if frozen.get(name) != now.get(name):
            what = "prompt hash" if kind == "prompt" else "model id"
            found.append(
                Finding(
                    kind,
                    f"{entry}:{name}",
                    f"{what} of {name!r} changed without refreshed recordings and baselines",
                )
            )
    return found


def _compare_metrics(
    entry: BaselineEntry, values: Mapping[str, float], tolerances: Mapping[str, float]
) -> list[Finding]:
    found: list[Finding] = []
    for name, frozen in sorted(entry.metrics.items()):
        subject = f"{entry.runner}:{name}"
        tolerance = tolerances.get(frozen.kind)
        if tolerance is None:
            found.append(Finding("tolerance", subject, f"no tolerance for kind {frozen.kind!r}"))
        elif name not in values:
            found.append(Finding("metric", subject, "the replay did not produce this metric"))
        elif values[name] < frozen.baseline - tolerance - EPSILON:
            found.append(
                Finding(
                    "metric",
                    subject,
                    f"{values[name]:.4f} is below baseline {frozen.baseline:.4f} "
                    f"by more than {tolerance}",
                )
            )
    return found


def _check_entry(
    entry: BaselineEntry, runners: Mapping[str, ReplayRunner], tolerances: Mapping[str, float]
) -> list[Finding]:
    runner = runners.get(entry.runner)
    if runner is None:
        return [Finding("runner", entry.runner, "no replay runner is registered for this entry")]
    try:
        result = runner()
    except RecordingMissError as exc:
        return [Finding("recording", entry.runner, f"stale or missing recording: {exc}")]
    return (
        _diff("prompt", entry.runner, entry.prompt_hashes, result.prompt_hashes)
        + _diff("model", entry.runner, entry.models, result.models)
        + _compare_metrics(entry, result.values, tolerances)
    )


def _check_lock(gates_path: Path, lock_path: Path | None) -> list[Finding]:
    if lock_path is None:
        return []
    try:
        locked = read_lock(lock_path)
    except OSError as exc:
        raise GateConfigError(f"cannot read the gate lock {lock_path.name}: {exc}") from exc
    if gates_hash(gates_path) == locked:
        return []
    return [Finding("lock", gates_path.name, "tolerances differ from gates.lock; review needed")]


def run_gate(
    baselines_path: Path,
    gates_path: Path,
    runners: Mapping[str, ReplayRunner] | None = None,
    *,
    lock_path: Path | None = None,
) -> GateReport:
    baselines = load_baselines(baselines_path)
    if baselines is None or not baselines.entries:
        return GateReport(frozen=False)
    tolerances = load_tolerances(gates_path)
    findings: list[Finding] = _check_lock(gates_path, lock_path)
    available = REPLAY_RUNNERS if runners is None else runners
    with sockets_disabled():
        for entry in baselines.entries:
            findings += _check_entry(entry, available, tolerances)
    return GateReport(findings, checked=sum(len(e.metrics) for e in baselines.entries))
