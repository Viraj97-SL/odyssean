"""Install the pinned spaCy `en_core_web_sm` wheel, on explicit request only (EXP-018, C33 pattern).

    uv run python scripts/cvml/install_spacy_model.py

Downloads the wheel named in `src/odyssean/cv/ml/spacy_model_manifest.json` over HTTPS into a
fresh temporary directory, refuses it unless its SHA-256 and size match the manifest, then runs
`uv pip install` on the verified file. Nothing else downloads a model; the runtime only loads
what is installed and checks the version. Note that `uv sync` removes packages that are not in the
lock, so re-run this after a sync, or use `uv run --no-sync`.
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path

import httpx

from odyssean.cv.ml.ner import pinned_manifest

TIMEOUT_S = 120.0


def _download(url: str, target: Path) -> None:
    with httpx.stream("GET", url, follow_redirects=True, timeout=TIMEOUT_S) as response:
        response.raise_for_status()
        with target.open("wb") as handle:
            handle.writelines(response.iter_bytes())


def main() -> int:
    manifest = pinned_manifest()
    if not str(manifest["source_url"]).startswith("https://"):
        sys.stderr.write("the pinned URL is not HTTPS; refusing\n")
        return 2
    with tempfile.TemporaryDirectory(prefix="odyssean-spacy-model-") as staging:
        wheel = Path(staging) / manifest["wheel"]
        _download(manifest["source_url"], wheel)
        digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
        if digest != manifest["wheel_sha256"] or wheel.stat().st_size != manifest["wheel_bytes"]:
            sys.stderr.write(
                "the downloaded wheel differs from the pinned manifest; nothing installed\n"
            )
            return 1
        command = ["uv", "pip", "install", str(wheel)]
        return subprocess.run(command, check=False).returncode  # noqa: S603


if __name__ == "__main__":
    raise SystemExit(main())
