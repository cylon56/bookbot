"""Browser tests for Tier 1 Fava side-pane UI: drawer collapse at <=1100px, single-row header filters down to 700px,
2-column dashboard rows down to 986px, flush-left .bb-footer in drawer mode, Escape/navigation auto-close, and the
books.yaml `fava.compact_sidebar` opt-out."""

from __future__ import annotations

from pathlib import Path

import books
import pytest
import yaml

VIEWPORTS = (700, 960, 985, 986, 1006, 1100, 1101, 1280)
PHONE_VIEWPORTS = (320, 390)
HEIGHT = 900
DRAWER_WIDTHS = (700, 960, 985, 986, 1006, 1100)
EXPANDED_WIDTHS = (1101, 1280)
OPS_EXT_LINE = '\n2020-01-01 custom "fava-extension" "bookbot.fava.ops_ext"\n'


def _prepare_book(root: Path, *, with_ops_ext: bool = True, simple: bool = False,
                  compact_sidebar: bool | None = None) -> Path:
    prefs_path = root / books.PREFS
    prefs = yaml.safe_load(prefs_path.read_text(encoding="utf-8"))
    prefs.setdefault("view", {})["simple"] = simple
    prefs_path.write_text(yaml.safe_dump(prefs, sort_keys=False), encoding="utf-8", newline="\n")

    if with_ops_ext:
        main = root / books.BOOK / "main.beancount"
        main.write_text(main.read_text(encoding="utf-8") + OPS_EXT_LINE, encoding="utf-8", newline="\n")

    if compact_sidebar is not None:
        cfg_path = root / "books.yaml"
        cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
        fava_cfg = dict(cfg.get("fava") or {})
        fava_cfg["compact_sidebar"] = compact_sidebar
        cfg["fava"] = fava_cfg
        cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8", newline="\n")

    books.commit_all(root, "configure sidepane ui test")
    return root


def _wait_sidepane(page, *, enabled: bool) -> None:
    if enabled:
        page.wait_for_selector("#bookbot-sidepane-style", state="attached")
    else:
        page.wait_for_load_state("networkidle")
        assert page.locator("#bookbot-sidepane-style").count() == 0


def _wait_aside_offscreen(page) -> None:
    page.wait_for_function("""() => {
      const aside = document.querySelector("body > aside");
      if (!aside) return false;
      const r = aside.getBoundingClientRect();
      return r.left + r.width <= 1 && !aside.classList.contains("active");
    }""")


def _wait_aside_onscreen(page, *, expected_width: int, expect_active: bool) -> None:
    page.wait_for_function(
        """([minWidth, needActive]) => {
          const aside = document.querySelector("body > aside");
          if (!aside) return false;
          const r = aside.getBoundingClientRect();
          const activeOk = needActive ? aside.classList.contains("active") : !aside.classList.contains("active");
          return activeOk && r.left >= -1 && r.left <= 1 && r.width >= minWidth;
        }""",
        arg=[expected_width, expect_active],
    )


def _assert_aside_visibility(page, expected: str) -> None:
    val = page.evaluate("() => getComputedStyle(document.querySelector('body > aside')).visibility")
    assert val == expected, val


def _assert_header_and_no_overflow(page, width: int, *, single_row: bool = True) -> None:
    page.wait_for_function("() => document.documentElement.scrollWidth <= document.documentElement.clientWidth")
    metrics = page.evaluate("""() => {
      const header = document.querySelector("body > header");
      const inputs = [...document.querySelectorAll("body > header .flex-row input")];
      const rects = inputs.map((el) => el.getBoundingClientRect());
      const tops = rects.map((r) => r.top);
      return {
        scrollWidth: document.documentElement.scrollWidth,
        clientWidth: document.documentElement.clientWidth,
        headerHeight: header ? header.getBoundingClientRect().height : 0,
        inputCount: inputs.length,
        allVisible: rects.every((r) => r.width > 0 && r.height > 0),
        maxRight: rects.length ? Math.max(...rects.map((r) => r.right)) : 0,
        topSpread: tops.length ? Math.max(...tops) - Math.min(...tops) : 999,
      };
    }""")
    assert metrics["scrollWidth"] <= metrics["clientWidth"], (width, metrics)
    assert metrics["inputCount"] == 3, (width, metrics)
    assert metrics["allVisible"] is True, (width, metrics)
    assert metrics["maxRight"] <= width + 1, (width, metrics)
    if single_row:
        assert metrics["topSpread"] <= 4, (width, metrics)
        assert metrics["headerHeight"] <= 64, (width, metrics)


def _assert_aside_width_var(page, expected: str) -> None:
    val = page.evaluate("() => getComputedStyle(document.documentElement).getPropertyValue('--aside-width').trim()")
    assert val == expected, val


def _assert_two_col_layout(page, width: int, *, side_by_side: bool) -> None:
    # Let MUI layout and ECharts resize settle after viewport changes.
    page.wait_for_function(
        """(wantSideBySide) => {
          const cards = [...document.querySelectorAll(".MuiCard-root")];
          const find = (title) => cards.find((c) => {
            const h = c.querySelector("h3.title");
            return h && h.textContent.trim() === title;
          });
          const a = find("Came in and went out, last 12 months");
          const b = find("Spending this month by category");
          if (!a || !b) return false;
          const r1 = a.getBoundingClientRect();
          const r2 = b.getBoundingClientRect();
          if (wantSideBySide) {
            return Math.abs(r1.y - r2.y) < 5 && r2.x >= r1.x + r1.width - 1;
          }
          return r2.y >= r1.y + r1.height - 1 && Math.abs(r1.x - r2.x) < 5;
        }""",
        arg=side_by_side,
    )
    page.wait_for_function("() => document.documentElement.scrollWidth <= document.documentElement.clientWidth")
    assert page.evaluate("() => document.documentElement.scrollWidth <= document.documentElement.clientWidth"), width


def test_drawer_breakpoints_header_filters_and_overflow(book, serve, new_page):
    server = serve(_prepare_book(book("demo"), with_ops_ext=True, simple=False))
    page = new_page(size=(1280, HEIGHT))
    books.go(page, server, "overview")
    _wait_sidepane(page, enabled=True)
    base_url = page.url.split("/extension/")[0]

    for url, is_dashboard in (
        (f"{base_url}/extension/FavaDashboards/?dashboard=overview", True),
        (f"{base_url}/income_statement/", False),
        (f"{base_url}/extension/BookbotOps/", False),
    ):
        page.goto(url)
        if is_dashboard:
            books.settled(page)
        else:
            page.wait_for_selector("body > header")
        _wait_sidepane(page, enabled=True)
        for width in VIEWPORTS:
            page.set_viewport_size({"width": width, "height": HEIGHT})
            if width in DRAWER_WIDTHS:
                _assert_aside_width_var(page, "0px")
                _wait_aside_offscreen(page)
                _assert_aside_visibility(page, "hidden")
                assert page.locator("body > .aside-buttons > button").is_visible(), (url, width)
            else:
                _assert_aside_width_var(page, "160px")
                _wait_aside_onscreen(page, expected_width=150, expect_active=False)
                _assert_aside_visibility(page, "visible")
                assert not page.locator("body > .aside-buttons").is_visible(), (url, width)
            _assert_header_and_no_overflow(page, width)


@pytest.mark.parametrize("width", PHONE_VIEWPORTS)
def test_phone_widths_wrap_header_without_overflow(book, serve, new_page, width):
    server = serve(_prepare_book(book("demo"), with_ops_ext=True, simple=False))
    page = new_page(size=(width, HEIGHT))
    books.go(page, server, "overview")
    _wait_sidepane(page, enabled=True)
    base_url = page.url.split("/extension/")[0]

    for url, is_dashboard in (
        (f"{base_url}/extension/FavaDashboards/?dashboard=overview", True),
        (f"{base_url}/income_statement/", False),
    ):
        page.goto(url)
        if is_dashboard:
            books.settled(page)
        else:
            page.wait_for_selector("body > header")
        _wait_sidepane(page, enabled=True)
        _assert_aside_width_var(page, "0px")
        _wait_aside_offscreen(page)
        _assert_aside_visibility(page, "hidden")
        _assert_header_and_no_overflow(page, width, single_row=False)


def test_closed_drawer_excluded_from_tab_order_and_print_hides_controls(book, serve, new_page):
    server = serve(_prepare_book(book("demo"), with_ops_ext=True, simple=False))
    page = new_page(size=(960, HEIGHT))
    books.go(page, server, "overview")
    _wait_sidepane(page, enabled=True)
    _wait_aside_offscreen(page)
    _assert_aside_visibility(page, "hidden")

    # Closed drawer is not reachable by Tab from the '+' button in .aside-buttons.
    page.locator("body > .aside-buttons > a").focus()
    for _ in range(6):
        page.keyboard.press("Tab")
        assert not page.evaluate("() => !!document.activeElement?.closest('body > aside')")

    # Opening the drawer makes it visible; navigating via a sidebar link closes it and restores visible focus.
    page.locator("body > .aside-buttons > button").click()
    _wait_aside_onscreen(page, expected_width=200, expect_active=True)
    _assert_aside_visibility(page, "visible")
    page.locator("body > aside a", has_text="Balance Sheet").click()
    page.wait_for_url("**/balance_sheet/**")
    _wait_aside_offscreen(page)
    _assert_aside_visibility(page, "hidden")
    focus_info = page.evaluate("""() => {
      const el = document.activeElement;
      return {
        inAside: !!el?.closest("body > aside"),
        isToggle: el === document.querySelector("body > .aside-buttons > button"),
      };
    }""")
    assert focus_info == {"inAside": False, "isToggle": True}, focus_info

    for _ in range(6):
        page.keyboard.press("Tab")
        assert not page.evaluate("() => !!document.activeElement?.closest('body > aside')")

    # Print media still hides drawer controls and sidebar.
    page.emulate_media(media="print")
    print_displays = page.evaluate("""() => ({
      buttons: getComputedStyle(document.querySelector("body > .aside-buttons")).display,
      aside: getComputedStyle(document.querySelector("body > aside")).display,
    })""")
    assert print_displays == {"buttons": "none", "aside": "none"}, print_displays
    page.emulate_media(media="screen")


def test_escape_inside_open_drawer_restores_focus_and_open_print_hides_overlay(book, serve, new_page):
    server = serve(_prepare_book(book("demo"), with_ops_ext=True, simple=False))
    page = new_page(size=(960, HEIGHT))
    books.go(page, server, "overview")
    _wait_sidepane(page, enabled=True)
    _wait_aside_offscreen(page)

    page.locator("body > .aside-buttons > button").click()
    _wait_aside_onscreen(page, expected_width=200, expect_active=True)
    page.locator("body > aside a", has_text="Balance Sheet").focus()
    page.keyboard.press("Escape")
    _wait_aside_offscreen(page)
    _assert_aside_visibility(page, "hidden")
    assert page.locator("body > aside.active").count() == 0
    assert page.locator("body > .aside-buttons.active").count() == 0
    assert page.locator("body > .overlay").count() == 0
    assert page.evaluate("() => document.activeElement === document.querySelector('body > .aside-buttons > button')")

    # Print media at 700px with the drawer open hides buttons, aside, AND overlay.
    page.set_viewport_size({"width": 700, "height": HEIGHT})
    _wait_aside_offscreen(page)
    page.locator("body > .aside-buttons > button").click()
    _wait_aside_onscreen(page, expected_width=200, expect_active=True)
    page.emulate_media(media="print")
    print_displays = page.evaluate("""() => ({
      buttons: getComputedStyle(document.querySelector("body > .aside-buttons")).display,
      aside: getComputedStyle(document.querySelector("body > aside")).display,
      overlay: getComputedStyle(document.querySelector("body > .overlay")).display,
    })""")
    assert print_displays == {"buttons": "none", "aside": "none", "overlay": "none"}, print_displays
    page.emulate_media(media="screen")


@pytest.mark.parametrize(("width", "height"), [(320, 568), (700, 390)])
def test_short_height_to_sort_drawer_link_above_bb_footer(book, serve, new_page, width, height):
    server = serve(_prepare_book(book("demo"), with_ops_ext=True, simple=False))
    page = new_page(size=(width, height))
    books.go(page, server, "to-sort")
    _wait_sidepane(page, enabled=True)
    page.locator(".bb-footer").wait_for(state="visible")
    _wait_aside_offscreen(page)

    page.locator("body > .aside-buttons > button").click()
    _wait_aside_onscreen(page, expected_width=200, expect_active=True)
    last_link = page.locator("body > aside a", has_text="Bookbot")
    last_link.evaluate("""(el) => {
      const aside = document.querySelector("body > aside");
      aside.scrollTop = aside.scrollHeight;
      el.scrollIntoView({ block: "end" });
    }""")
    hit_ok = last_link.evaluate("""(el) => {
      const r = el.getBoundingClientRect();
      const top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      return !!top && (top === el || el.contains(top));
    }""")
    assert hit_ok is True, (width, height)
    last_link.click()
    page.wait_for_url("**/extension/BookbotOps/**")
    _wait_aside_offscreen(page)


@pytest.mark.parametrize(("width", "height"), [(390, 600), (700, 400)])
def test_scrolled_compact_page_controls_do_not_intercept_taps(book, serve, new_page, width, height):
    server = serve(_prepare_book(book("demo"), with_ops_ext=True, simple=False))
    page = new_page(scheme="light", size=(width, height))
    books.go(page, server, "overview")
    _wait_sidepane(page, enabled=True)
    base_url = page.url.split("/extension/")[0]
    page.goto(f"{base_url}/extension/BookbotOps/")
    first_btn = page.locator("#bookbot-read button").first
    first_btn.wait_for(state="visible")
    _wait_aside_offscreen(page)

    # Scroll so the first Bookbot action sits in the top band (y=10) where fixed ☰/+ would overlap.
    scrolled = first_btn.evaluate("""(el) => {
      window.scrollBy(0, el.getBoundingClientRect().top - 10);
      const r = el.getBoundingClientRect();
      const controls = document.querySelector("body > .aside-buttons").getBoundingClientRect();
      const x = Math.max(r.left + 8, 24);
      const y = r.top + r.height / 2;
      const top = document.elementFromPoint(x, y);
      return {
        controlsBottom: controls.bottom,
        btnTop: r.top,
        btnHits: !!top && (top === el || el.contains(top)),
      };
    }""")
    assert scrolled["controlsBottom"] <= 0, (width, height, scrolled)
    assert scrolled["btnHits"] is True, (width, height, scrolled)


@pytest.mark.parametrize("width", [700, 960])
def test_drawer_opens_closes_on_nav_and_escape_with_svelte_sync(book, serve, new_page, width):
    server = serve(_prepare_book(book("demo"), with_ops_ext=True, simple=False))
    page = new_page(size=(width, HEIGHT))
    books.go(page, server, "overview")
    _wait_sidepane(page, enabled=True)
    _wait_aside_offscreen(page)

    toggle = page.locator("body > .aside-buttons > button")
    toggle.click()
    _wait_aside_onscreen(page, expected_width=200, expect_active=True)
    assert page.locator("body > aside.active").count() == 1
    assert page.locator("body > .aside-buttons.active").count() == 1
    assert page.locator("body > .overlay").count() == 1
    aside_box = page.locator("body > aside").bounding_box()
    assert aside_box is not None and abs(aside_box["width"] - 200) <= 1

    # Navigating via a sidebar link auto-closes the drawer and keeps Svelte state synced.
    page.locator("body > aside a", has_text="Balance Sheet").click()
    page.wait_for_url("**/balance_sheet/**")
    _wait_aside_offscreen(page)
    assert page.locator("body > aside.active").count() == 0
    assert page.locator("body > .aside-buttons.active").count() == 0
    assert page.locator("body > .overlay").count() == 0

    # Re-opening works on the very first click (Svelte state did not desync).
    toggle.click()
    _wait_aside_onscreen(page, expected_width=200, expect_active=True)
    assert page.locator("body > .overlay").count() == 1

    # Escape closes the drawer cleanly, and re-opening works on the first click again.
    page.keyboard.press("Escape")
    _wait_aside_offscreen(page)
    assert page.locator("body > aside.active").count() == 0
    assert page.locator("body > .aside-buttons.active").count() == 0
    assert page.locator("body > .overlay").count() == 0

    toggle.click()
    _wait_aside_onscreen(page, expected_width=200, expect_active=True)
    assert page.locator("body > .overlay").count() == 1


@pytest.mark.parametrize("with_ops_ext", [True, False])
def test_two_column_dashboard_rows_stack_below_986px(book, serve, new_page, with_ops_ext):
    server = serve(_prepare_book(book("demo"), with_ops_ext=with_ops_ext, simple=False))
    page = new_page(size=(1280, HEIGHT))
    books.go(page, server, "overview")
    _wait_sidepane(page, enabled=with_ops_ext)

    for width in VIEWPORTS:
        page.set_viewport_size({"width": width, "height": HEIGHT})
        _assert_two_col_layout(page, width, side_by_side=width >= 986)


def test_bb_footer_aligns_flush_left_in_drawer_mode(book, serve, new_page):
    server = serve(_prepare_book(book("demo"), with_ops_ext=True, simple=False))
    page = new_page(size=(1280, HEIGHT))
    books.go(page, server, "to-sort")
    _wait_sidepane(page, enabled=True)
    footer = page.locator(".bb-footer")
    footer.wait_for(state="visible")

    for width in VIEWPORTS:
        page.set_viewport_size({"width": width, "height": HEIGHT})
        if width in DRAWER_WIDTHS:
            _assert_aside_width_var(page, "0px")
            page.wait_for_function("""() => {
              const el = document.querySelector(".bb-footer");
              return el && el.getBoundingClientRect().left <= 0.5;
            }""")
            box = footer.bounding_box()
            assert box is not None and box["x"] <= 0.5, (width, box)
        else:
            _assert_aside_width_var(page, "160px")
            page.wait_for_function("""() => {
              const el = document.querySelector(".bb-footer");
              return el && el.getBoundingClientRect().left >= 150;
            }""")
            box = footer.bounding_box()
            assert box is not None and box["x"] >= 150, (width, box)


def test_books_yaml_compact_sidebar_opt_out(book, serve, new_page):
    server = serve(_prepare_book(book("demo"), with_ops_ext=True, simple=False, compact_sidebar=False))
    page = new_page(size=(960, HEIGHT))
    books.go(page, server, "overview")
    _wait_sidepane(page, enabled=False)

    for width in (960, 1006):
        page.set_viewport_size({"width": width, "height": HEIGHT})
        assert page.locator("#bookbot-sidepane-style").count() == 0
        _assert_aside_width_var(page, "160px")
        _wait_aside_onscreen(page, expected_width=150, expect_active=False)
        assert not page.locator("body > .aside-buttons").is_visible(), width
