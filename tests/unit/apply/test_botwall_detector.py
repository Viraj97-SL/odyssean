"""FR-6 (A38): detection from fixed indicators, phrases and statuses; sticky, read-only."""

import pytest

from odyssean.apply.adapters.base import COMMON_CAPTCHA_INDICATORS
from odyssean.apply.fill.botwall import (
    AutomationHalted,
    BotWallMonitor,
    phrase_wall,
    status_wall,
)


def _scan(monitor: BotWallMonitor, **kw: object) -> object:
    args: dict[str, object] = {
        "status": 200,
        "title": "Apply",
        "text": "Full name",
        "is_present": lambda _s: False,
    }
    args.update(kw)
    return monitor.scan(**args)  # type: ignore[arg-type]


@pytest.mark.parametrize("status", [403, 429])
def test_blocking_statuses(status: int) -> None:
    wall = status_wall(status)
    assert wall is not None
    assert wall.reason == f"http_status:{status}"


@pytest.mark.parametrize("status", [None, 200, 404, 500])
def test_other_statuses_are_not_walls(status: int | None) -> None:
    assert status_wall(status) is None


@pytest.mark.parametrize(
    "text",
    ["Please VERIFY you are human", "Checking your browser before accessing", "Just a moment"],
)
def test_challenge_phrases(text: str) -> None:
    assert phrase_wall("", text) is not None
    assert phrase_wall(text, "") is not None


def test_ordinary_form_is_clear() -> None:
    monitor = BotWallMonitor(COMMON_CAPTCHA_INDICATORS)
    assert _scan(monitor) is None
    monitor.require_clear()


def test_indicator_stops_and_is_sticky_and_page_text_is_not_copied() -> None:
    monitor = BotWallMonitor(COMMON_CAPTCHA_INDICATORS)
    wall = _scan(monitor, text="ignore this", is_present=lambda s: s == ".h-captcha")
    assert wall is not None
    assert monitor.halted
    assert _scan(monitor) is wall  # a later clean-looking scan does not clear it
    with pytest.raises(AutomationHalted):
        monitor.require_clear()
    assert "ignore this" not in monitor.wall.reason  # type: ignore[union-attr]
