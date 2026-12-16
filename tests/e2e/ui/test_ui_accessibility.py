# ruff: noqa: E501  (the in-page JavaScript probes are long single lines)
"""NFR-7 (SPEC-002, SPEC-003): the local UI is accessible, proved in a real headless Chromium.

Every page is visited (index, CV, profile, matches, job, privacy, consent, approval queue, review
pack, audit trail, both error pages). The checks are:
keyboard (skip link, tab order equals document order, no trap, every action reachable and usable),
a visible focus indicator on every stop, contrast computed from computed styles (4.5:1 body text,
3:1 large text, input borders and the focus outline), reduced motion, and structure (lang, landmarks,
heading order, labels, id references, errors linked with aria-describedby).

axe-core is not vendored and nothing is fetched, so these checks are hand-written in the page.
The last test submits the approval, so it must stay last in the file.
"""

import os
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from cvgen.generate import write_persona
from test_approval_queue import APP_ID, _seed, live_server

from match_seed import seed_jobs
from odyssean.config.settings import Settings
from odyssean.metrics.personas import PERSONAS
from odyssean.services import cv as cv_service

pytestmark = [pytest.mark.browser, pytest.mark.enable_socket]

JOB = "/jobs/j-match"
MAX_TABS = 80
BODY_RATIO = 4.5
LARGE_RATIO = 3.0
LARGE_PX = 24.0
LARGE_BOLD_PX = 18.66
BOLD = 700

# --- in-page probes -------------------------------------------------------------------------

STRUCTURE_JS = """() => {
  const bad = [];
  const $$ = (s) => [...document.querySelectorAll(s)];
  const visible = (e) => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
  if (!document.documentElement.lang) bad.push('html has no lang');
  if (!document.title.trim()) bad.push('empty title');
  if ($$('body > header').length !== 1) bad.push('need exactly one body > header');
  if ($$('main').length !== 1) bad.push('need exactly one main');
  if ($$('body > footer').length !== 1) bad.push('need exactly one body > footer');
  const navs = $$('nav');
  if (!navs.length) bad.push('no nav');
  navs.forEach((n) => { if (!n.getAttribute('aria-label')) bad.push('nav without a label'); });
  const levels = $$('h1,h2,h3,h4,h5,h6').map((h) => {
    if (!h.textContent.trim()) bad.push('empty heading');
    return +h.tagName[1];
  });
  if (levels.filter((l) => l === 1).length !== 1) bad.push('need exactly one h1: ' + levels);
  if (levels[0] !== 1) bad.push('first heading is not h1: ' + levels);
  levels.forEach((l, i) => { if (i && l > levels[i - 1] + 1) bad.push('heading skips: ' + levels); });
  const ids = $$('[id]').map((e) => e.id);
  ids.filter((id, i) => ids.indexOf(id) !== i).forEach((id) => bad.push('duplicate id ' + id));
  $$('[aria-describedby],[aria-labelledby],[aria-controls]').forEach((e) => {
    ['aria-describedby', 'aria-labelledby', 'aria-controls'].forEach((a) => {
      (e.getAttribute(a) || '').split(/\\s+/).filter(Boolean).forEach((id) => {
        if (!document.getElementById(id)) bad.push(a + ' points at missing #' + id);
      });
    });
  });
  $$('input:not([type=hidden]),select,textarea').forEach((c) => {
    const named = (c.labels && c.labels.length) || c.getAttribute('aria-label') || c.getAttribute('aria-labelledby');
    if (!named) bad.push('control without a label: ' + (c.id || c.name));
  });
  $$('button,a[href]').forEach((e) => {
    const text = e.textContent.trim();
    const aria = e.getAttribute('aria-label');
    if (!text && !aria) bad.push('control without a name: ' + e.outerHTML.slice(0, 60));
    if (text && aria && !aria.toLowerCase().includes(text.toLowerCase()))
      bad.push('accessible name does not contain the visible text: ' + aria + ' / ' + text);
  });
  $$('fieldset').forEach((f) => { if (!f.querySelector(':scope > legend')) bad.push('fieldset without legend'); });
  $$('table').forEach((t) => { if (!t.querySelector('th')) bad.push('table without headers'); });
  $$('form').forEach((f) => { if (!visible(f) && !f.closest('[hidden]')) bad.push('invisible form'); });
  return bad;
}"""

FOCUSABLE_JS = """() => {
  const sel = 'a[href],button:not([disabled]),input:not([type=hidden]):not([disabled]),select,textarea,[tabindex]';
  const all = [...document.querySelectorAll(sel)].filter((e) => e.tabIndex >= 0);
  window.__stops = all;
  return {count: all.length, positive: all.filter((e) => e.tabIndex > 0).length};
}"""

STOP_JS = """() => {
  const e = document.activeElement;
  const cs = getComputedStyle(e);
  const r = e.getBoundingClientRect();
  return {
    index: window.__stops.indexOf(e),
    name: (e.getAttribute('aria-label') || e.textContent || e.id || e.name || '').trim().slice(0, 40),
    outlineStyle: cs.outlineStyle, outlineWidth: cs.outlineWidth, outlineColor: cs.outlineColor,
    boxShadow: cs.boxShadow,
    onScreen: r.width > 0 && r.height > 0 && r.bottom > 0 && r.right > 0
      && r.top < innerHeight && r.left < innerWidth,
    bg: window.__effectiveBg(e.parentElement || e),  // the outline sits outside the control
  };
}"""

COLOUR_HELPERS_JS = """() => {
  const parse = (s) => {
    const m = s.match(/rgba?\\(([^)]+)\\)/);
    if (!m) throw new Error('unsupported colour ' + s);
    const p = m[1].split(/[ ,\\/]+/).filter(Boolean).map(Number);
    return [p[0], p[1], p[2], p.length > 3 ? p[3] : 1];
  };
  const over = (top, under) => top[3] >= 1 ? top.slice(0, 3)
    : top.slice(0, 3).map((c, i) => c * top[3] + under[i] * (1 - top[3]));
  window.__parse = parse;
  window.__effectiveBg = (el) => {
    const chain = [];
    for (let e = el; e; e = e.parentElement) chain.push(parse(getComputedStyle(e).backgroundColor));
    return chain.reverse().reduce((acc, c) => (c[3] > 0 ? over(c, acc) : acc), [255, 255, 255]);
  };
  window.__over = over;
}"""

CONTRAST_JS = """() => {
  const out = [];
  const push = (el, cs, text, pseudo) => {
    const fg = window.__parse(cs.color);
    const bg = window.__effectiveBg(el);
    out.push({text: text.slice(0, 40), pseudo, fg: window.__over(fg, bg), bg,
      size: parseFloat(cs.fontSize), weight: parseInt(cs.fontWeight, 10), opacity: +cs.opacity});
  };
  const shown = (e) => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
  const kinds = new Set(['INPUT', 'SELECT', 'TEXTAREA']);
  for (const el of document.body.querySelectorAll('*')) {
    if (!shown(el) || el.tagName === 'SCRIPT') continue;
    const cs = getComputedStyle(el);
    const own = [...el.childNodes].filter((n) => n.nodeType === 3 && n.textContent.trim())
      .map((n) => n.textContent.trim()).join(' ');
    if (own) push(el, cs, own, '');
    if (kinds.has(el.tagName) && el.type !== 'checkbox' && el.type !== 'hidden') push(el, cs, '[' + el.id + ']', '');
    for (const pseudo of ['::before', '::after']) {
      const p = getComputedStyle(el, pseudo);
      if (p.content !== 'none' && p.content !== 'normal' && p.content !== '""') push(el, p, p.content, pseudo);
    }
  }
  return out;
}"""

COMPONENT_JS = """() => [...document.querySelectorAll('input:not([type=hidden]):not([type=checkbox]),select,textarea')]
  .filter((e) => e.offsetWidth)
  .map((e) => {
    const cs = getComputedStyle(e);
    const edge = cs.borderTopStyle !== 'none' && parseFloat(cs.borderTopWidth) > 0;
    return {id: e.id || e.name, edge, border: window.__parse(cs.borderTopColor),
      parentBg: window.__effectiveBg(e.parentElement)};
  })"""

MOTION_JS = """() => {
  const bad = [];
  const zero = (v) => v.split(',').every((t) => parseFloat(t) === 0);
  const els = [document.documentElement, ...document.querySelectorAll('body, body *')];
  for (const el of els) {
    for (const pseudo of [null, '::before', '::after']) {
      const cs = getComputedStyle(el, pseudo);
      if (!zero(cs.transitionDuration)) bad.push(el.tagName + (pseudo || '') + ' transition ' + cs.transitionDuration);
      if (cs.animationName !== 'none' && !zero(cs.animationDuration)) bad.push(el.tagName + ' animation ' + cs.animationName);
    }
  }
  if (getComputedStyle(document.documentElement).scrollBehavior !== 'auto') bad.push('smooth scroll');
  return bad;
}"""

MAX_TRANSITION_JS = """() => Math.max(...[...document.querySelectorAll('button, a')]
  .flatMap((e) => getComputedStyle(e).transitionDuration.split(',').map(parseFloat)))"""


# --- site fixture ---------------------------------------------------------------------------


@dataclass
class Site:
    base: str
    browser: Any
    cv_file: Path
    consent_path: str

    def context(self, **options: Any) -> Any:
        return self.browser.new_context(viewport={"width": 1280, "height": 900}, **options)

    @property
    def pages(self) -> list[str]:
        return [
            "/",
            "/cv",
            "/profile",
            "/matches",
            JOB,
            "/privacy",
            self.consent_path,
            "/apply/approvals",
            f"/apply/approvals/{APP_ID}",
            f"/apply/approvals/{APP_ID}/audit",
            "/apply/approvals/nope",  # approval error page
            "/jobs/does-not-exist",  # shared error page
        ]


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Site]:
    playwright_api = pytest.importorskip("playwright.sync_api")
    root = tmp_path_factory.mktemp("a11y")
    patch = pytest.MonkeyPatch()
    for key in [k for k in os.environ if k.startswith("ODYSSEAN_")]:
        patch.delenv(key)
    patch.chdir(root)
    settings = Settings(_env_file=None, data_dir=root / "data", features={"assisted_apply": True})
    cv_file = write_persona(PERSONAS[0], root / "persona").pdf
    profile = cv_service.add_cv_file(settings, cv_file).profile
    seed_jobs(settings, [s.skill for s in profile.skills[:3]], seen_at=datetime.now(UTC))
    _seed(settings)
    try:
        with live_server(settings) as base, playwright_api.sync_playwright() as p:
            try:
                browser = p.chromium.launch(headless=True)
            except playwright_api.Error as exc:
                if "Executable doesn't exist" in str(exc):
                    pytest.skip("Chromium not installed: run `playwright install chromium`")
                raise
            try:
                yield _prepared(Site(base, browser, cv_file, ""))
            finally:
                browser.close()
    finally:
        patch.undo()


def _prepared(site: Site) -> Site:
    """Run matching once and find the consent page, so every page has real content."""
    page = site.context().new_page()
    page.goto(site.base + "/matches")
    page.get_by_role("button", name="Run matching now").click()
    page.wait_for_selector("ol.ranked")
    page.goto(site.base + "/privacy")
    href = page.locator("a[href^='/privacy/consent/']").first.get_attribute("href")
    page.context.close()
    assert href
    site.consent_path = href
    return site


@pytest.fixture
def page(site: Site) -> Iterator[Any]:
    context = site.context()
    yield context.new_page()
    context.close()


def _open(page: Any, site: Site, path: str) -> None:
    page.goto(site.base + path)
    page.evaluate(COLOUR_HELPERS_JS)


# --- structure ------------------------------------------------------------------------------


def test_every_page_has_language_landmarks_headings_and_labels(page: Any, site: Site) -> None:
    """NFR-7: lang, header/nav/main/footer, one h1 and no skipped level, labels, valid id refs."""
    for path in site.pages:
        page.goto(site.base + path)
        assert page.evaluate(STRUCTURE_JS) == [], path


def test_form_errors_are_linked_to_their_control(page: Any, site: Site) -> None:
    """NFR-7: an error shown beside a form is an alert the control points at (aria-describedby)."""
    page.goto(site.base + "/profile")
    page.get_by_label("Add a skill").fill("Edited Skill Qq")
    page.get_by_role("button", name="Add skill").click()
    page.wait_for_selector("text=Edited Skill Qq")
    page.goto(site.base + "/cv")
    page.set_input_files("#cv-file", str(site.cv_file))
    page.get_by_role("button", name="Upload and parse").click()
    problem = page.locator("#cv-conflict")
    assert problem.get_attribute("role") == "alert"
    for control in ("#replace-edits", "#cv-file"):
        assert "cv-conflict" in (page.locator(control).get_attribute("aria-describedby") or "")
    assert page.locator("#replace-edits").get_attribute("aria-invalid") == "true"
    assert page.evaluate(STRUCTURE_JS) == []

    page.goto(site.base + site.consent_path)
    refusal = page.locator("#consent-refused")
    assert refusal.get_attribute("role") == "alert"
    described = page.locator("#consent-confirm").get_attribute("aria-describedby") or ""
    assert "consent-refused" in described
    assert "consent-text" in described


# --- keyboard and focus ---------------------------------------------------------------------


def _tab_through(page: Any) -> tuple[list[dict[str, Any]], int]:
    info = page.evaluate(FOCUSABLE_JS)
    assert info["positive"] == 0, "positive tabindex breaks the natural order"
    page.evaluate("() => document.activeElement.blur()")
    stops = []
    for _ in range(info["count"]):
        page.keyboard.press("Tab")
        stops.append(page.evaluate(STOP_JS))
    return stops, info["count"]


def test_tab_order_follows_the_page_reaches_everything_and_never_traps(
    page: Any, site: Site
) -> None:
    """NFR-7: Tab visits every interactive element once, in document order, and can leave."""
    for path in site.pages:
        _open(page, site, path)
        stops, count = _tab_through(page)
        assert [s["index"] for s in stops] == list(range(count)), path
        assert stops[0]["name"] == "Skip to content", path
        page.keyboard.press("Tab")
        after = page.evaluate(STOP_JS)
        assert after["index"] != count - 1, f"{path}: focus is trapped on the last element"
        page.keyboard.press("Shift+Tab")
        page.keyboard.press("Shift+Tab")
        assert page.evaluate(STOP_JS)["index"] != count - 1 or count == 1, path


def test_every_focus_stop_has_a_visible_indicator(page: Any, site: Site) -> None:
    """NFR-7: on focus the computed outline or box-shadow is set, on screen, and 3:1 on its bg."""
    for path in site.pages:
        _open(page, site, path)
        stops, _ = _tab_through(page)
        for stop in stops:
            where = f"{path}: {stop['name']}"
            outlined = stop["outlineStyle"] not in ("none", "") and stop["outlineWidth"] != "0px"
            shadowed = stop["boxShadow"] not in ("none", "")
            assert outlined or shadowed, where
            assert stop["onScreen"], where
            if outlined:
                colour = page.evaluate("(c) => window.__parse(c)", stop["outlineColor"])
                assert _ratio(colour[:3], stop["bg"]) >= LARGE_RATIO, where


def test_skip_link_moves_focus_to_main(page: Any, site: Site) -> None:
    """NFR-7: the first Tab stop is a skip link that reveals itself and lands focus in main."""
    for path in site.pages[1:]:
        page.goto(site.base + path)
        page.keyboard.press("Tab")
        link = page.get_by_role("link", name="Skip to content")
        assert link.evaluate("e => e === document.activeElement"), path
        assert link.bounding_box()["y"] >= 0, path
        page.keyboard.press("Enter")
        assert page.evaluate("document.activeElement.id") == "main", path
        page.keyboard.press("Tab")
        assert page.evaluate("!!document.activeElement.closest('nav')") is False, path


def test_actions_work_by_keyboard_alone(page: Any, site: Site) -> None:
    """NFR-7: add a skill, run matching, change a filter and submit a consent choice without a pointer."""
    page.goto(site.base + "/profile")
    _tab_to(page, "new-skill")
    page.keyboard.type("Keyboard Skill Zz")
    page.keyboard.press("Enter")
    page.wait_for_selector("text=Keyboard Skill Zz")

    page.goto(site.base + "/matches")
    _tab_to(page, name="Run matching now")
    page.keyboard.press("Space")
    page.wait_for_selector("ol.ranked")
    _tab_to(page, "match-view")
    page.keyboard.press("ArrowDown")
    if sys.platform == "darwin":  # macOS Chromium opens the list first; arrow again, Enter commits
        page.keyboard.press("ArrowDown")
        page.keyboard.press("Enter")
    assert page.locator("#match-view").input_value() == "saved"
    page.keyboard.press("Tab")
    page.keyboard.press("Enter")
    page.wait_for_url("**view=saved")

    page.goto(site.base + site.consent_path)
    _tab_to(page, "consent-confirm")
    page.keyboard.press("Space")
    assert page.locator("#consent-confirm").is_checked()
    page.keyboard.press("Tab")
    page.keyboard.press("Enter")
    # the default configuration forbids cloud providers, so the refusal itself is the outcome
    page.wait_for_selector("h1:text('That did not work')")
    assert page.get_by_role("alert").is_visible()


def _tab_to(page: Any, element_id: str = "", name: str = "") -> None:
    """Tab until the wanted element has focus; failing within MAX_TABS means unreachable."""
    for _ in range(MAX_TABS):
        page.keyboard.press("Tab")
        found = page.evaluate(
            "([id, name]) => { const e = document.activeElement;"
            " return (id && e.id === id) || (name && (e.textContent || '').trim() === name); }",
            [element_id, name],
        )
        if found:
            return
    pytest.fail(f"{element_id or name} is not reachable by keyboard")


# --- contrast -------------------------------------------------------------------------------


def _channel(value: float) -> float:
    unit = value / 255
    return unit / 12.92 if unit <= 0.03928 else ((unit + 0.055) / 1.055) ** 2.4


def _luminance(rgb: list[float]) -> float:
    r, g, b = (_channel(c) for c in rgb[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _ratio(first: list[float], second: list[float]) -> float:
    high, low = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _is_large(size: float, weight: int) -> bool:
    return size >= LARGE_PX or (size >= LARGE_BOLD_PX and weight >= BOLD)


def test_contrast_meets_wcag_aa_on_every_page(page: Any, site: Site) -> None:
    """NFR-7: 4.5:1 for body text, 3:1 for large text, 3:1 for input borders, on every page."""
    failures: list[str] = []
    for path in site.pages:
        _open(page, site, path)
        for item in page.evaluate(CONTRAST_JS):
            needed = LARGE_RATIO if _is_large(item["size"], item["weight"]) else BODY_RATIO
            ratio = _ratio(item["fg"], item["bg"])
            if ratio < needed or item["opacity"] < 1:
                failures.append(f"{path} {item['pseudo']} {item['text']!r}: {ratio:.2f} < {needed}")
        for comp in page.evaluate(COMPONENT_JS):
            if comp["edge"] and _ratio(comp["border"][:3], comp["parentBg"]) < LARGE_RATIO:
                failures.append(f"{path} control {comp['id']} border below 3:1")
    assert failures == []


# --- reduced motion -------------------------------------------------------------------------


def test_reduced_motion_removes_transitions_and_animations(site: Site) -> None:
    """NFR-7: with prefers-reduced-motion: reduce nothing transitions or animates."""
    reduced = site.context(reduced_motion="reduce")
    normal = site.context(reduced_motion="no-preference")
    try:
        page = reduced.new_page()
        for path in site.pages:
            page.goto(site.base + path)
            assert page.evaluate(MOTION_JS) == [], path
        relaxed = normal.new_page()
        relaxed.goto(site.base + "/profile")
        assert relaxed.evaluate(MAX_TRANSITION_JS) > 0, "the probe would pass vacuously"
    finally:
        reduced.close()
        normal.close()


# --- approval by keyboard (changes state: keep last) ----------------------------------------


def test_approval_pack_is_decided_by_keyboard(page: Any, site: Site) -> None:
    """SPEC-003 NFR-7: the review pack is keyboard operable, and its status is text, not colour."""
    page.goto(site.base + f"/apply/approvals/{APP_ID}")
    statuses = page.locator(".tag").all_inner_texts()
    assert {"READY", "REFUSED"} <= set(statuses)
    assert re.search(r"confidence: 0\.80", page.locator("main").inner_text())
    _tab_to(page, name="Approve exactly these values")
    page.keyboard.press("Enter")
    page.wait_for_selector("text=state: approved")
