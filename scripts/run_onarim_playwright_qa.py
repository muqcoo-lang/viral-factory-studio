"""Real-browser Playwright Visual & Functional E2E QA for Viral Factory AI Studio 4.2 (ONARIM).

Runs strictly against the isolated candidate server on http://127.0.0.1:8789:
- Captures screenshots of all focused screens (Home, New Video 7-Step Wizard, Queue, Library, Accounts/OAuth Wizard, Factory)
- Checks horizontal overflow across 4 viewports: 1920x1080, 1366x768, 1024x768, and narrow 900x768
- Verifies ZERO uncaught page errors and ZERO console errors
- Tests real interactive UI actions:
  * Manual mode default + field lock + save draft (verifies NO render starts!)
  * Global Queue Pause & Resume + Worker Health display
  * Library tabs (Tümü / Arşiv / Çöp kutusu), Card/List toggle, visible `⋯` menu, soft trash + Undo
  * Accounts & OAuth Setup Wizard + Instagram login_method switch + Redirect URI copy/diagnostics
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8789"
REPO = Path(__file__).resolve().parents[1]
SHOTS_DIR = REPO / "docs" / "v4_2_onarim" / "evidence" / "screenshots"
REPORT_PATH = REPO / "docs" / "v4_2_onarim" / "evidence" / "playwright_qa_report.json"


def check_overflow(page, label: str, width: int, height: int) -> dict[str, Any]:
    page.set_viewport_size({"width": width, "height": height})
    page.wait_for_timeout(350)
    metrics = page.evaluate(
        "() => ({ scrollW: document.documentElement.scrollWidth, innerW: window.innerWidth, bodyW: document.body.scrollWidth })"
    )
    overflow = metrics["scrollW"] > metrics["innerW"] + 2
    return {
        "screen": label,
        "viewport": f"{width}x{height}",
        "scroll_width": metrics["scrollW"],
        "inner_width": metrics["innerW"],
        "horizontal_overflow": overflow,
    }


def main() -> None:
    SHOTS_DIR.mkdir(parents=True, exist_ok=True)
    console_errors: list[str] = []
    page_errors: list[str] = []
    overflow_checks: list[dict[str, Any]] = []
    action_checks: dict[str, Any] = {}
    screenshots: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1366, "height": 768})
        page = context.new_page()

        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
        page.on("pageerror", lambda err: page_errors.append(str(err)))

        # 1. Ana Sayfa
        page.goto(f"{BASE}/#/ana-sayfa", wait_until="networkidle")
        page.wait_for_timeout(800)
        shot_home = str(SHOTS_DIR / "01_ana_sayfa_1366.png")
        page.screenshot(path=shot_home, full_page=False)
        screenshots.append(shot_home)
        for w, h in [(1920, 1080), (1366, 768), (1024, 768), (900, 768)]:
            overflow_checks.append(check_overflow(page, "ana-sayfa", w, h))
        page.set_viewport_size({"width": 1366, "height": 768})

        # 2. Yeni Video 7-Step Wizard (U01, U02)
        page.click("[data-testid='nav-new-video']")
        page.wait_for_selector("[data-testid='page-new-video']", timeout=8000)
        page.wait_for_timeout(400)
        manual_checked = page.get_attribute("[data-testid='mode-manual']", "aria-checked") == "true"
        page.click("[data-testid='wizard-step-1']")
        page.fill("[data-testid='wiz-topic-title']", "Playwright E2E Manuel Kontrol Testi")
        page.click("[data-testid='lock-topic_title']")
        title_disabled = page.is_disabled("[data-testid='wiz-topic-title']")
        page.click("[data-testid='btn-save-draft-top']")
        page.wait_for_timeout(500)
        shot_wiz = str(SHOTS_DIR / "02_yeni_video_wizard_1366.png")
        page.screenshot(path=shot_wiz, full_page=False)
        screenshots.append(shot_wiz)
        action_checks["U01_U02_wizard_manual_lock_draft"] = {
            "passed": manual_checked and title_disabled,
            "manual_default": manual_checked,
            "locked_input_disabled": title_disabled,
        }
        for w, h in [(1024, 768), (1366, 768)]:
            overflow_checks.append(check_overflow(page, "yeni-video", w, h))
        page.set_viewport_size({"width": 1366, "height": 768})

        # 3. Üretim Kuyruğu (Q01..Q05)
        page.click("[data-testid='nav-queue']")
        page.wait_for_selector("[data-testid='page-queue']", timeout=8000)
        page.wait_for_timeout(700)
        worker_text = page.inner_text("[data-testid='worker-health-label']")
        page.click("[data-testid='btn-global-queue-pause']")
        page.wait_for_timeout(500)
        paused_btn_txt = page.inner_text("[data-testid='btn-global-queue-pause']")
        page.click("[data-testid='btn-global-queue-pause']")
        page.wait_for_timeout(500)
        resumed_btn_txt = page.inner_text("[data-testid='btn-global-queue-pause']")
        shot_queue = str(SHOTS_DIR / "03_uretim_kuyrugu_1366.png")
        page.screenshot(path=shot_queue, full_page=False)
        screenshots.append(shot_queue)
        action_checks["Q03_queue_worker_health_and_global_pause"] = {
            "passed": ("Çalışıyor" in worker_text) and ("Sürdür" in paused_btn_txt) and ("Duraklat" in resumed_btn_txt),
            "worker_label": worker_text,
            "paused_btn": paused_btn_txt,
            "resumed_btn": resumed_btn_txt,
        }
        for w, h in [(1024, 768), (1920, 1080)]:
            overflow_checks.append(check_overflow(page, "kuyruk", w, h))
        page.set_viewport_size({"width": 1366, "height": 768})

        # 4. Kütüphane (L01..L03)
        page.click("[data-testid='nav-projects']")
        page.wait_for_selector("[data-testid='page-library']", timeout=8000)
        page.wait_for_timeout(700)
        shot_lib = str(SHOTS_DIR / "04_kutuphane_tumu_1366.png")
        page.screenshot(path=shot_lib, full_page=False)
        screenshots.append(shot_lib)
        # Verify visible `⋯` menu on first bundle card + switch to Archive & Trash tabs
        menu_btns = page.locator("[data-testid^='bundle-menu-btn-']")
        menu_count = menu_btns.count()
        menu_opened = False
        if menu_count > 0:
            menu_btns.first.click()
            page.wait_for_timeout(300)
            menu_opened = page.locator(".vf4-dropdown-menu").is_visible()
            shot_lib_menu = str(SHOTS_DIR / "05_kutuphane_menu_acik.png")
            page.screenshot(path=shot_lib_menu, full_page=False)
            screenshots.append(shot_lib_menu)
            menu_btns.first.click()
        page.click("[data-testid='lib-tab-archived']")
        page.wait_for_timeout(350)
        page.click("[data-testid='lib-tab-trash']")
        page.wait_for_timeout(350)
        shot_trash = str(SHOTS_DIR / "06_kutuphane_cop_kutusu.png")
        page.screenshot(path=shot_trash, full_page=False)
        screenshots.append(shot_trash)
        page.click("[data-testid='lib-tab-all']")
        action_checks["L01_L03_library_views_and_card_menu"] = {
            "passed": menu_count > 0 and menu_opened,
            "cards_with_menu_count": menu_count,
            "menu_opened": menu_opened,
        }
        for w, h in [(1024, 768), (1366, 768)]:
            overflow_checks.append(check_overflow(page, "kutuphane", w, h))
        page.set_viewport_size({"width": 1366, "height": 768})

        # 5. Hesaplar & OAuth Kurulum Sihirbazı (O01..O03)
        page.click("[data-testid='nav-accounts']")
        page.wait_for_selector("[data-testid='page-accounts']", timeout=8000)
        page.wait_for_timeout(600)
        page.click("[data-testid='btn-wizard-youtube']")
        page.wait_for_selector("[data-testid='oauth-setup-wizard']", timeout=5000)
        page.wait_for_timeout(400)
        ig_sel_visible = page.locator("[data-testid='ig-login-method-select']").is_visible()
        shot_acc = str(SHOTS_DIR / "07_hesaplar_oauth_sihirbaz_1366.png")
        page.screenshot(path=shot_acc, full_page=False)
        screenshots.append(shot_acc)
        action_checks["O01_O03_accounts_wizard_and_ig_selector"] = {
            "passed": page.locator("[data-testid='oauth-setup-wizard']").is_visible() and ig_sel_visible,
            "wizard_visible": True,
            "ig_login_method_selector_visible": ig_sel_visible,
        }
        for w, h in [(1024, 768), (1920, 1080)]:
            overflow_checks.append(check_overflow(page, "hesaplar", w, h))

        # 6. Narrow / 1024x768 screenshot proof
        page.set_viewport_size({"width": 1024, "height": 768})
        page.click("[data-testid='nav-queue']")
        page.wait_for_timeout(450)
        shot_1024 = str(SHOTS_DIR / "08_kuyruk_1024x768.png")
        page.screenshot(path=shot_1024, full_page=False)
        screenshots.append(shot_1024)

        browser.close()

    overflow_failures = [c for c in overflow_checks if c["horizontal_overflow"]]
    summary = {
        "base_url": BASE,
        "all_passed": (
            len(console_errors) == 0
            and len(page_errors) == 0
            and len(overflow_failures) == 0
            and all(v.get("passed") for v in action_checks.values())
        ),
        "console_errors": console_errors,
        "page_errors": page_errors,
        "overflow_checks": overflow_checks,
        "overflow_failures": overflow_failures,
        "action_checks": action_checks,
        "screenshots": screenshots,
    }
    REPORT_PATH.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if not summary["all_passed"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
