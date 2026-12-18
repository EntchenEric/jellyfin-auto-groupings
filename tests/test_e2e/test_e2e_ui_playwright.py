"""Playwright browser E2E test against the live app + real Jellyfin server."""

from __future__ import annotations

import pytest
import requests

from .conftest import CSRF_HEADERS, api_get, wait_sync_rate_limit

pytestmark = pytest.mark.e2e


@pytest.mark.e2e
def test_web_ui_end_to_end_in_browser(e2e_session) -> None:
    """Drive the real dashboard in headless Chromium with zero console/HTTP errors."""
    playwright_sync = pytest.importorskip("playwright.sync_api")

    console_errors: list[str] = []
    page_errors: list[str] = []
    failed_requests: list[tuple[int, str]] = []

    try:
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on(
                "console",
                lambda msg: (
                    console_errors.append(msg.text) if msg.type == "error" else None
                ),
            )
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.on(
                "response",
                lambda resp: (
                    failed_requests.append((resp.status, resp.url))
                    if resp.status >= 400
                    else None
                ),
            )

            page.goto(f"{e2e_session['app_url']}/", wait_until="networkidle")
            page.wait_for_timeout(1500)

            # Status indicator should report Connected
            status_text = page.locator("#status-text").inner_text()
            assert "connected" in status_text.lower(), (
                f"Expected Connected status, got {status_text!r}"
            )

            # Select Tag source type and verify real Jellyfin tags populate
            page.fill("#group_name", "UI E2E Classics")
            page.select_option("#source_type", "tag")
            page.wait_for_timeout(500)
            tag_values = page.locator(
                "#metadata_rules_container .rule-value-select option"
            ).evaluate_all("els => els.map(e => e.value)")
            assert "classic" in tag_values, (
                f"Real Jellyfin tag 'classic' missing from UI select: {tag_values[:20]}"
            )

            # Select 'classic' and run Preview Filter
            page.select_option(
                "#metadata_rules_container .rule-value-select", "classic"
            )
            page.click("#preview-fetch-btn")
            page.wait_for_timeout(1500)
            preview_text = page.locator("#preview_result").inner_text()
            assert "4" in preview_text, f"Unexpected preview result: {preview_text!r}"

            # Save the group via the form
            page.click("#add-group-btn")
            page.wait_for_timeout(1000)
            assert "UI E2E Classics" in page.locator("#groups-list").inner_text()

            # Preview All modal
            page.click("#topbar-preview-btn")
            page.wait_for_timeout(1500)
            assert page.locator("#preview-sync-modal").is_visible()
            assert "UI E2E Classics" in page.locator("#preview-sync-modal").inner_text()
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)

            # Sync All via confirmation modal
            wait_sync_rate_limit()
            page.click("#topbar-sync-btn")
            page.wait_for_timeout(500)
            page.click("#confirm-sync-go-btn")
            page.wait_for_timeout(2500)
            results_text = page.locator("#sync-results-content").inner_text()
            assert "UI E2E Classics" in results_text
            assert "4" in results_text

            # Clean Up modal opens cleanly
            page.click("#topbar-cleanup-btn")
            page.wait_for_timeout(1000)
            assert page.locator("#cleanup-modal").is_visible()
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)

            # Interactive Onboarding Tour opens and steps through to Finish
            page.click("#topbar-tour-btn")
            page.wait_for_selector("#onboarding-popover", state="visible", timeout=5000)
            for _ in range(5):
                page.click("#onboarding-next-btn")
                page.wait_for_timeout(150)
            assert page.locator("#onboarding-next-btn").inner_text().strip() == "Finish"
            page.click("#onboarding-next-btn")
            page.wait_for_timeout(200)
            assert not page.locator("#onboarding-popover").is_visible()

            browser.close()
    finally:
        cfg = api_get(e2e_session, "/api/config")
        cfg["groups"] = [
            g for g in cfg.get("groups", []) if g.get("name") != "UI E2E Classics"
        ]
        cfg["api_key"] = e2e_session["api_key"]
        requests.post(
            f"{e2e_session['app_url']}/api/config",
            json=cfg,
            headers=CSRF_HEADERS,
            timeout=15,
        )

    assert not console_errors, f"Browser console errors: {console_errors}"
    assert not page_errors, f"Uncaught page errors: {page_errors}"
    assert not failed_requests, f"Failed HTTP requests: {failed_requests}"
