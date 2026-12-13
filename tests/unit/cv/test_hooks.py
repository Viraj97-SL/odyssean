"""EXP-018: the rule parser's opt-in hooks are inert by default and override only when asked."""

from collections.abc import Sequence

from odyssean.cv.hooks import ABSTAIN, NOT_A_HEADING, active_hooks, use_hooks
from odyssean.cv.parse import parse_cv_text
from odyssean.cv.sections import split_sections

CV = (
    "Ada Example\nada@example.com\n\nSummary\nWrites code.\n\nExperience\n"
    "Data Engineer at Acme Ltd 2020 - 2022\n- Built pipelines.\n\nSkills\nPython, SQL\n"
)


class _Fixed:
    def __init__(self, heading: str = ABSTAIN, name: str | None = None) -> None:
        self._heading = heading
        self._name = name

    def heading(self, line_start: int, line: str) -> str:
        return self._heading if line.strip() == "Skills" else ABSTAIN

    def vetoes_anchor(self, line_start: int, line: str) -> bool:
        return False

    def title_first(self, header: str, first: str, second: str) -> bool | None:
        return None

    def header_name(self, lines: Sequence[str], rule_name: str | None) -> str | None:
        return self._name or rule_name


def _kinds() -> list[str]:
    return [s.kind for s in split_sections(CV).sections]


def test_no_hooks_by_default() -> None:
    assert active_hooks() is None


def test_abstaining_hooks_change_nothing() -> None:
    plain = parse_cv_text(CV, source_file_hash="a" * 64, parse_method="t")
    with use_hooks(_Fixed()):
        hooked = parse_cv_text(CV, source_file_hash="a" * 64, parse_method="t")
    assert hooked == plain


def test_a_hook_can_remove_a_heading_and_is_restored_after() -> None:
    assert "skills" in _kinds()
    with use_hooks(_Fixed(NOT_A_HEADING)):
        assert "skills" not in _kinds()
    assert active_hooks() is None
    assert "skills" in _kinds()


def test_a_hook_can_name_the_header() -> None:
    with use_hooks(_Fixed(name="Grace Hopper")):
        profile = parse_cv_text(CV, source_file_hash="a" * 64, parse_method="t")
    assert profile.identity.name == "Grace Hopper"
