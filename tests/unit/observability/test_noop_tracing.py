"""FR-31, NFR-10 (AC-31): no endpoint, no opentelemetry import, and calls are still recorded."""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

SCRIPT = textwrap.dedent(
    """
    import asyncio, sys
    from pathlib import Path

    from sqlalchemy import select

    from odyssean.config.settings import Settings
    from odyssean.llm.call_context import prompt_scope
    from odyssean.llm.call_log import CallLogClient, EvalStoreCallSink
    from odyssean.llm.protocol import LLMResponse
    from odyssean.observability.tool_spans import agent_span, tool_span
    from odyssean.observability.tracing import make_tracer
    from odyssean.storage.eval_store import ensure_eval_store, migrate_eval_store
    from odyssean.storage.eval_tables import llm_call

    class Inner:
        name = "gemini"
        enabled = True
        async def complete(self, prompt, *, max_output_tokens=None):
            return LLMResponse(text="x", input_tokens=2, output_tokens=3, cost_usd=0.5)

    settings = Settings(_env_file=None, data_dir=Path(sys.argv[1]))
    engine = ensure_eval_store(settings)
    migrate_eval_store(engine, settings)
    tracer = make_tracer({})
    client = CallLogClient(inner=Inner(), sink=EvalStoreCallSink(engine), model="m", tracer=tracer)
    with agent_span(tracer, agent="a"), tool_span(tracer, tool="t", call_id="1", arguments={}):
        with prompt_scope("e" * 64):
            asyncio.run(client.complete("hello"))
    with engine.connect() as conn:
        rows = conn.execute(select(llm_call.c.prompt_hash, llm_call.c.outcome)).all()
    assert [tuple(r) for r in rows] == [("e" * 64, "ok")], rows
    leaked = sorted(m for m in sys.modules if m.startswith("opentelemetry"))
    assert not leaked, leaked
    print("clean")
    """
)


def test_no_otel_import_calls_still_recorded(tmp_path: Path) -> None:
    """FR-31: in a fresh interpreter with no endpoint, spans and calls leave no opentelemetry
    module loaded, and the `llm_call` row is written."""
    env_free = {k: v for k, v in __import__("os").environ.items() if not k.startswith("OTEL_")}
    result = subprocess.run(  # noqa: S603 - fixed interpreter and script
        [sys.executable, "-I", "-c", SCRIPT, str(tmp_path / "data")],
        capture_output=True,
        text=True,
        env=env_free,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.strip() == "clean"
