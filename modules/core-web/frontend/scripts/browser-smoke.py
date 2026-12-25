"""Optional M4 UI regression. Synthetic route fixtures only; no live data or network.

Build first with npm run build. Requires Python Playwright, a local Chromium
installation (playwright install chromium), and npm's axe-core dependency.
Run: python scripts/browser-smoke.py
"""

from __future__ import annotations

import json
import mimetypes
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import Route, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
AXE = ROOT / "node_modules" / "axe-core" / "axe.min.js"
ORIGIN = "https://da.test"
UID = "11111111-1111-4111-8111-111111111111"
OID = "22222222-2222-4222-8222-222222222222"
IDENTITY = {
    "user": {
        "id": UID,
        "login": "fixture",
        "displayName": "Сотрудник теста",
        "roleIds": [],
        "enabled": True,
        "kind": "employee",
    },
    "permissions": [
        "orders.read",
        "orders.write",
        "orders.internal.read",
        "orders.history.read",
    ],
}
ORDER = {
    "id": OID,
    "number": "DA-2030-000001",
    "title": "Проверка интерфейса",
    "externalStatus": "Черновик",
    "deadline": None,
    "deadlineDate": "2030-03-15",
    "characteristics": [],
    "state": "draft",
    "description": "Синтетический заказ",
    "source": "Тест",
    "archived": False,
    "blocked": False,
    "overdue": False,
    "clientId": None,
    "partnerIds": [],
    "assigneeIds": [],
    "workflowId": None,
    "workflowVersionId": None,
    "currentStageId": None,
    "createdAt": "2030-03-01T10:00:00Z",
    "updatedAt": "2030-03-01T10:00:00Z",
}
fixture_available = False
patch_conflicts = 0


def fulfill(route: Route, value: object, status: int = 200) -> None:
    route.fulfill(
        status=status,
        content_type="application/json",
        headers={"ETag": f'"{OID}:1"', "Cache-Control": "no-store"},
        body=json.dumps(value, ensure_ascii=False),
    )


def fixture(route: Route) -> None:
    global patch_conflicts
    url = urlparse(route.request.url)
    # No external services, including fonts, analytics or CDN scripts.
    if f"{url.scheme}://{url.netloc}" != ORIGIN:
        route.abort()
        raise AssertionError(f"Unexpected external request: {url.netloc}")
    path = url.path
    if path == "/api/v1/auth/login":
        assert route.request.method == "POST"
        if not fixture_available:
            fulfill(
                route, {"code": "AUTH_UNAVAILABLE", "message": "Сервис недоступен"}, 503
            )
        else:
            fulfill(
                route,
                {
                    **IDENTITY,
                    "accessToken": "fixture-only",
                    "expiresAt": "2999-01-01T00:00:00Z",
                },
            )
        return
    if path.startswith("/api/v1/"):
        assert route.request.headers.get("authorization") == "Bearer fixture-only"
        if path == "/api/v1/auth/me":
            fulfill(route, IDENTITY)
        elif path == "/api/v1/auth/logout":
            route.fulfill(status=204, body="")
        elif path == "/api/v1/orders":
            fulfill(
                route, {"data": [ORDER], "totalItems": 1, "page": 1, "pageSize": 20}
            )
        elif path == f"/api/v1/orders/{OID}":
            if route.request.method == "PATCH":
                patch_conflicts += 1
                assert route.request.headers.get("if-match") == f'"{OID}:1"'
                assert route.request.headers.get("idempotency-key")
                fulfill(
                    route, {"code": "STALE_VERSION", "message": "Заказ изменён"}, 412
                )
            else:
                fulfill(route, ORDER)
        elif path in (f"/api/v1/orders/{OID}/stages", f"/api/v1/orders/{OID}/history"):
            fulfill(route, {"data": [], "totalItems": 0, "page": 1, "pageSize": 20})
        else:
            raise AssertionError(f"Unexpected API route: {path}")
        return
    if path == "/favicon.ico":
        route.fulfill(status=404, body="")
        return
    file = (DIST / ("index.html" if path == "/" else path.lstrip("/"))).resolve()
    assert file.is_relative_to(DIST.resolve()) and file.is_file(), (
        f"Missing asset: {path}"
    )
    mime = mimetypes.guess_type(file)[0] or "application/octet-stream"
    route.fulfill(status=200, content_type=mime, body=file.read_bytes())


def check_layout(page, width: int) -> None:
    page.set_viewport_size({"width": width, "height": 900})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), (
        f"Overflow at {width}px"
    )
    page.evaluate("document.fonts.ready")
    assert page.evaluate("document.fonts.check('400 14px Nunito')")
    if not page.evaluate("typeof axe !== 'undefined'"):
        page.add_script_tag(path=str(AXE))
    result = page.evaluate("""
        async () => (await axe.run(document, {runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21a','wcag21aa']}})).violations
    """)
    assert not result, f"WCAG violations at {width}px: {[v['id'] for v in result]}"


def main() -> None:
    global fixture_available
    assert (DIST / "index.html").is_file() and AXE.is_file(), (
        "Build before browser smoke"
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.route("**/*", fixture)
        page.goto(ORIGIN)
        page.get_by_role("heading", name="Вход в систему").wait_for()
        for width in (320, 375, 768, 1024, 1440):
            check_layout(page, width)
        page.get_by_label("Имя учётной записи").fill("fixture")
        page.get_by_label("Пароль").fill("test-only")
        page.get_by_role("button", name="Войти", exact=True).click()
        page.get_by_role("alert").wait_for()
        assert "Сервис недоступен" in page.get_by_role("alert").inner_text()
        fixture_available = True
        page.get_by_role("button", name="Войти", exact=True).click()
        page.get_by_role("heading", name="Заказы", exact=True).wait_for()
        page.get_by_text("Проверка интерфейса", exact=True).first.wait_for()
        for width in (320, 375, 768, 1024, 1440):
            check_layout(page, width)
        page.set_viewport_size({"width": 1440, "height": 900})
        page.get_by_role("link", name="Проверка интерфейса", exact=True).first.click()
        page.get_by_role("heading", name="Проверка интерфейса", exact=True).wait_for()
        for width in (320, 375, 768, 1024, 1440):
            check_layout(page, width)
        page.get_by_role("button", name="Редактировать", exact=True).click()
        page.get_by_label("Описание", exact=True).fill("Несохранённый ввод")
        page.get_by_role("button", name="Сохранить заказ", exact=True).click()
        page.get_by_text("Данные изменились", exact=True).wait_for()
        assert patch_conflicts >= 1
        assert (
            page.get_by_label("Описание", exact=True).input_value()
            == "Несохранённый ввод"
        )
        page.keyboard.press("Tab")
        assert page.evaluate("document.activeElement !== document.body")
        browser.close()
    print(
        "PASS: responsive M4 login, order list/detail, D refusal, conflict and WCAG checks"
    )


if __name__ == "__main__":
    main()
