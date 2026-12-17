"""SPEC-005 FR-51, NFR-6 (L80): the MCP SDK stays out of the default and snapshot paths."""

from __future__ import annotations

import subprocess
import sys

PROBE = (
    "import sys\n"
    "import odyssean, odyssean.cli.app\n"
    "import odyssean.snapshot.build, odyssean.cli.weekly\n"
    "loaded = sorted(m for m in sys.modules if m == 'mcp' or m.startswith(('mcp.', 'mcp_types'))"
    " or m.startswith('odyssean.mcp'))\n"
    "print(','.join(loaded))\n"
)


def test_cli_and_snapshot_import_no_mcp() -> None:
    """FR-51: importing the CLI and the snapshot path loads neither the SDK nor odyssean.mcp."""
    result = subprocess.run(  # noqa: S603 (fixed argv, no shell)
        [sys.executable, "-I", "-c", PROBE],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    assert result.stdout.strip() == ""
