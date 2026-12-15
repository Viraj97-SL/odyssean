"""FR-32, FR-33: the Pydantic AI adapter passes the same suite; the base never imports it."""

import subprocess
import sys
from pathlib import Path

import pytest

from odyssean.agents.conformance import CHECKS, run_conformance

pytest.importorskip("pydantic_ai")

from odyssean.agents.pydanticai_runtime import PydanticAIRuntime


async def test_suite_passes_for_pydanticai_adapter(tmp_path: Path) -> None:
    """FR-33: the adapter passes every conformance check with stubbed models."""
    results = await run_conformance(
        lambda llm, registry, tmp: PydanticAIRuntime(llm, registry, transcript_dir=tmp), tmp_path
    )
    assert len(results) == len(CHECKS)
    assert [(r.name, r.detail) for r in results if not r.passed] == []


def test_default_install_does_not_import_pydantic_ai() -> None:
    """FR-32: importing the agents package, the loop and the CLI never imports the framework."""
    code = (
        "import sys, odyssean.agents.loop, odyssean.agents.conformance, odyssean.cli;"
        "sys.exit(1 if 'pydantic_ai' in sys.modules else 0)"
    )
    # fixed interpreter and a literal script: nothing untrusted reaches the call
    completed = subprocess.run([sys.executable, "-c", code], check=False)  # noqa: S603
    assert completed.returncode == 0
