"""NFR-2/NFR-7, T-08, T-29: licence gate keeps GPL/AGPL out and tolerates LGPL dev tools."""

from pathlib import Path

import licence_gate as gate


def test_flags_gpl_and_allows_lgpl_dev() -> None:
    """GPL and AGPL are flagged anywhere; LGPL is allowed for dev tools only."""
    findings = gate.check(
        [
            gate.Package("badlib", "1.0", "GNU General Public License v3 (GPLv3)"),
            gate.Package("worse", "1.0", "AGPL-3.0-only"),
            gate.Package("devtool", "1.0", "GNU Lesser General Public License v3 (LGPLv3)"),
            gate.Package("runtime-lgpl", "1.0", "LGPL-3.0-or-later"),
            gate.Package("fine", "1.0", "MIT"),
        ],
        runtime={"badlib", "worse", "runtime-lgpl", "fine"},
    )
    flagged = {f.name for f in findings}
    assert flagged == {"badlib", "worse", "runtime-lgpl"}


def test_unknown_licence_is_flagged() -> None:
    """A package with no licence metadata is reported for manual review."""
    findings = gate.check([gate.Package("mystery", "1", "")], runtime={"mystery"})
    assert [f.name for f in findings] == ["mystery"]


def test_permissive_and_mpl_pass() -> None:
    packages = [
        gate.Package("a", "1", "MIT"),
        gate.Package("b", "1", "Apache-2.0"),
        gate.Package("c", "1", "BSD-3-Clause"),
        gate.Package("d", "1", "Mozilla Public License 2.0 (MPL 2.0)"),
    ]
    assert gate.check(packages, runtime={"a", "b", "c"}) == []


def test_runtime_names_parsed_from_requirements() -> None:
    text = (
        "# comment\n"
        "pydantic==2.14.4 \\\n    --hash=sha256:abc\n"
        "Typing_Extensions==4.16.0 ; python_version < '3.13'\n"
    )
    assert gate.parse_runtime_names(text) == {"pydantic", "typing-extensions"}


def test_extra_requirements_count_as_runtime() -> None:
    """A67 (T-47): an extra's LGPL package is flagged when the export has extras."""
    exported = "playwright==1.66.0\ngreenlet==3.1.0\n    # via playwright\nlgpl-thing==1.0\n"
    runtime = gate.parse_runtime_names(exported)
    packages = [
        gate.Package("playwright", "1.66.0", "Apache-2.0"),
        gate.Package("greenlet", "3.1.0", "MIT AND Python-2.0"),
        gate.Package("lgpl-thing", "1.0", "LGPL-3.0-or-later"),
    ]
    assert [f.name for f in gate.check(packages, runtime)] == ["lgpl-thing"]
    assert gate.check(packages, runtime=set()) == []  # without extras it was waved through


def test_flags_non_permissive_model_licence() -> None:
    """NFR-2, T-39, C86: a pinned model must carry a permissive licence; the NVIDIA Open Model
    Licence, a non-commercial licence, GPL and an unknown or empty licence are refused."""
    entries = [
        gate.ModelEntry("org/apache", "Apache-2.0"),
        gate.ModelEntry("org/mit", "mit"),
        gate.ModelEntry("org/bsd", "BSD-3-Clause"),
        gate.ModelEntry("org/nvidia", "NVIDIA Open Model License"),
        gate.ModelEntry("org/noncommercial", "CC-BY-NC-4.0"),
        gate.ModelEntry("org/gpl", "GPL-3.0-only"),
        gate.ModelEntry("org/blank", ""),
    ]
    flagged = {f.name for f in gate.check_models(entries)}
    assert flagged == {"org/nvidia", "org/noncommercial", "org/gpl", "org/blank"}


def test_shipped_model_manifest_is_permissive() -> None:
    """Whatever is pinned in the repository passes the model licence check."""
    assert gate.check_models(gate.manifest_models(gate.DEFAULT_MANIFEST)) == []


def test_manifest_models_reads_the_pinned_licences(tmp_path: Path) -> None:
    manifest = tmp_path / "models_manifest.json"
    manifest.write_text(
        '{"models": [{"model_id": "a/b", "revision": "r", "licence": "MIT",'
        ' "weights_format": "safetensors", "files": []}]}',
        encoding="utf-8",
    )
    assert gate.manifest_models(manifest) == [gate.ModelEntry("a/b", "MIT")]
