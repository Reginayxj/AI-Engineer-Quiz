"""Opt-in real browser checks. Run explicitly with pytest tests/browser_library.py."""
import csv
import os
import threading
import time
from urllib.parse import parse_qs, urlsplit

import pytest
import uvicorn
from playwright.sync_api import expect, sync_playwright

from keepstack.app import app
from keepstack.config import config
from tests.harbor import generate


@pytest.fixture(scope="module")
def library(isolated_catalog):
    generate()
    settings = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    server = uvicorn.Server(settings)
    with settings.bind_socket() as sock:
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 15
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    pytest.fail("Test application did not start")
                time.sleep(0.05)
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            server.should_exit = True
            thread.join(timeout=10)


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as engine:
        with engine.chromium.launch(channel=os.getenv("KEEPSTACK_TEST_BROWSER")) as instance:
            yield instance


@pytest.fixture
def page(library, browser):
    with browser.new_context(base_url=library) as context:
        tab = context.new_page()
        errors = []
        tab.on("pageerror", lambda error: errors.append(str(error)))
        tab.set_default_timeout(8000)
        tab.goto("/")
        tab.fill("#login-user", config.admin_user)
        tab.fill("#login-pass", config.admin_password)
        tab.click("#login-form button")
        expect(tab.locator("#summary")).to_have_text("1–12 of 213 matches")
        yield tab
        assert not errors


def download(page):
    with page.expect_download() as event:
        page.click("#export")
    with event.value.path().open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        assert reader.fieldnames == [
            "uuid", "title", "description", "filename", "media_type", "tags", "created_at"
        ]
        return list(reader)


def test_library_workflow(page):
    page.fill("#search", "harbor")
    for selector, value in [
        ("#collection", "1"), ("#include", "approved"), ("#include", "campaign"),
        ("#exclude", "internal"), ("#media", "image"), ("#exclude", "draft"),
    ]:
        page.select_option(selector, value=value)
    expect(page.locator("#summary")).to_have_text("1–12 of 205 matches")
    page.click("#next")
    expect(page.locator("#page")).to_have_text("Page 2 of 18")
    rows = download(page)
    order = sorted(range(205), key=lambda i: (i % 2, i), reverse=True)
    assert [r["title"] for r in rows] == [f"Harbor {i}" for i in order]
    assert rows[0]["description"] == '海边, "日出"\r\n第二行'
    assert [r["uuid"] for r in rows[12:24]] == [
        card.get_attribute("data-uuid") for card in page.locator("#grid .card").all()
    ]
    page.select_option("#sort", "oldest")
    expect(page.locator("#prev")).to_be_disabled()
    expect(page.locator(".card .title").first).to_have_text("Harbor 0")
    page.click("#next")
    expect(page.locator("#prev")).to_be_enabled()
    page.select_option("#exclude", "approved")
    expect(page.locator("#summary")).to_have_text("0 matches")
    assert download(page) == []
    page.get_by_role("button", name="Exclude approved", exact=False).click()
    expect(page.locator("#page")).to_have_text("Page 1 of 18")
    page.click("#clear")
    expect(page.locator("#summary")).to_have_text("1–12 of 213 matches")
    expect(page.locator("#chips button")).to_have_count(0)


@pytest.mark.parametrize("fail_old", [False, True])
def test_old_response_after_new_search(page, fail_old):
    # Hold one request beyond the debounce period. No fixed network sleeps.
    held = []

    def intercept(route):
        if parse_qs(urlsplit(route.request.url).query).get("q") == ["harbor"]:
            held.append(route)
        else:
            route.continue_()

    page.route("**/api/assets?*", intercept)
    page.fill("#search", "harbor")
    expect(page.locator("#summary")).to_have_text("Loading…")
    with page.expect_request("**/api/assets?q=forest&*"):
        # Wait until Playwright has intercepted the older request.
        deadline = time.monotonic() + 5
        while not held and time.monotonic() < deadline:
            page.wait_for_timeout(25)
        assert held
        page.fill("#search", "forest")
    expect(page.locator("#summary")).to_have_text("1–1 of 1 matches")
    if fail_old:
        held[0].fulfill(status=500)
    else:
        held[0].fulfill(json={"items": [], "total": 0, "facets": {}})
    assert [r["title"] for r in download(page)] == ["Forest 306"]
    expect(page.locator("#grid .title")).to_have_text("Forest 306")
    expect(page.locator("#retry")).to_be_hidden()


def test_failed_search_then_retry(page):
    page.route("**/api/assets?*", lambda route: route.abort(), times=1)
    page.fill("#search", "forest")
    expect(page.locator("#retry")).to_be_visible()
    expect(page.locator("#export")).to_be_disabled()
    expect(page.locator("#grid .card")).to_have_count(0)
    page.click("#retry")
    expect(page.locator("#summary")).to_have_text("1–1 of 1 matches")
    expect(page.locator("#export")).to_be_enabled()


@pytest.mark.parametrize("failure", [401, 500, "html", "disconnect"])
def test_failed_download(page, failure):
    def fail(route):
        if failure == "disconnect":
            route.abort("connectionreset")
        elif failure == "html":
            route.fulfill(content_type="text/html", body="Temporarily unavailable")
        else:
            route.fulfill(status=failure)

    files = []
    page.on("download", files.append)
    page.route("**/api/assets/export.csv?*", fail, times=1)
    page.click("#export")
    expect(page.locator("#toast")).to_contain_text("CSV download failed")
    assert not files
    if failure == 401:
        expect(page.locator("#login-form")).to_be_visible()
        page.click("#login-form button")
    expect(page.locator("#export")).to_be_enabled()
    assert len(download(page)) == 213


def test_mobile_edit_and_literal_tag(page):
    page.set_viewport_size({"width": 390, "height": 844})
    page.select_option("#collection", "1")
    page.fill("#search", "forest")
    expect(page.locator("#summary")).to_have_text("1–1 of 1 matches")
    assert page.locator(".content").evaluate("el => el.scrollWidth <= el.clientWidth")
    path = "/api/assets/" + page.locator(".card").get_attribute("data-uuid")
    page.locator(".card").click()
    page.fill("#e-title", "Pending edit")
    page.route("**" + path, lambda route: route.fulfill(status=500), times=1)
    page.click("#d-save")
    expect(page.locator("#toast")).to_contain_text("Could not confirm")
    expect(page.locator("#e-title")).to_have_value("Pending edit")
    expect(page.locator("#d-save")).to_be_enabled()
    page.fill("#tag-add", "..")
    page.press("#tag-add", "Enter")
    remove = page.get_by_role("button", name="Remove ..", exact=True)
    expect(remove).to_be_visible()
    remove.click()
    expect(page.locator("#tag-add")).to_be_visible()
    expect(remove).not_to_be_attached()
    expect(page.locator("#e-title")).to_have_value("Pending edit")
    page.click("#drawer-close")
    assert [r["title"] for r in download(page)] == ["Forest 306"]


def test_last_page_and_legacy_collection_entry(page):
    page.click('[data-view="collections"]')
    page.locator(".collection-card").filter(has_text="Launch").click()
    expect(page.locator("#collection")).to_have_value("1")
    expect(page.locator("#summary")).to_have_text("1–12 of 212 matches")
    page.select_option("#media", "document")
    expect(page.locator("#summary")).to_have_text("1–1 of 1 matches")
    expect(page.locator("#next")).to_be_disabled()
    assert [r["title"] for r in download(page)] == ["Harbor 307"]


def test_search_timeout_recovers(page):
    # Hold a request until the actual transport deadline passes.
    held = []
    page.route("**/api/assets?*", held.append, times=1)
    page.fill("#search", "forest")
    expect(page.locator("#retry")).to_be_visible(timeout=21000)
    assert held
    page.click("#retry")
    expect(page.locator("#grid .title")).to_have_text("Forest 306")
