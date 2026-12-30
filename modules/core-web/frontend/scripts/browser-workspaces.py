"""M5/M6 responsive, keyboard and accessibility checks with local route fixtures.

No production data, live API, external network requests or real credentials.
Build first; requires local Playwright Chromium and axe-core.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from uuid import UUID

from playwright.sync_api import Route, sync_playwright

base_spec = importlib.util.spec_from_file_location(
    "browser_smoke", Path(__file__).with_name("browser-smoke.py")
)
assert base_spec is not None and base_spec.loader is not None
smoke = importlib.util.module_from_spec(base_spec)
base_spec.loader.exec_module(smoke)
ORDER_ID = smoke.OID
TASK_ID = "33333333-3333-4333-8333-333333333333"
INQUIRY_ID = "44444444-4444-4444-8444-444444444444"
DOCUMENT_ID = "55555555-5555-4555-8555-555555555555"
FILE_ID = "66666666-6666-4666-8666-666666666666"
VERSION_ID = "77777777-7777-4777-8777-777777777777"
NOTICE_ID = "88888888-8888-4888-8888-888888888888"
TIMESTAMP = "2030-03-10T10:00:00Z"


def page_data(*rows):
    return {"data": list(rows), "totalItems": len(rows), "page": 1, "pageSize": 20}


def identity(kind):
    common = ["notifications.read", "notifications.write", "workspace.preferences.read"]
    permissions = {
        "client": ["orders.read", "inquiries.read", "inquiries.write", "comments.read",
                   "comments.write", "orders.documents.read"],
        "partner": ["orders.partner_tasks.read", "orders.partner_tasks.execute",
                    "comments.read", "comments.write", "orders.documents.read", "orders.read"],
    }
    return {
        "user": {
            "id": smoke.UID, "login": kind, "displayName": "Участник проверки",
            "roleIds": [], "enabled": True, "kind": kind,
        },
        "permissions": common + permissions[kind],
    }


class Fixtures:
    def __init__(self, kind):
        self.kind = kind
        self.identity = identity(kind)
        self.reconciled = False
        self.read = False

    def document(self):
        partner = self.kind == "partner"
        ready = not partner or self.reconciled
        return {
            "id": DOCUMENT_ID, "fileId": FILE_ID, "versionId": VERSION_ID,
            "category": "partner" if partner else "working", "required": partner,
            "approvalMode": "none", "state": "active" if ready else "pending",
            "name": "Макет-длинное-название-для-проверки-узкой-страницы.pdf" if ready else None,
            "size": 102400 if ready else None, "revision": 2 if ready else 1,
            **({"partnerTaskId": TASK_ID, "ownResult": True} if partner else {}),
        }

    def __call__(self, route: Route):
        parsed = urlparse(route.request.url)
        assert f"{parsed.scheme}://{parsed.netloc}" == smoke.ORIGIN
        path, method = parsed.path, route.request.method
        if not path.startswith("/api/v1/"):
            return smoke.fixture(route)
        if path == "/api/v1/auth/login":
            assert method == "POST"
            return smoke.fulfill(route, {
                **self.identity, "accessToken": "fixture-only", "expiresAt": "2999-01-01T00:00:00Z"
            })
        assert route.request.headers.get("authorization") == "Bearer fixture-only"
        if path == "/api/v1/auth/me":
            return smoke.fulfill(route, self.identity)
        if path == "/api/v1/me/preferences":
            assert method == "GET"
            return smoke.fulfill(route, {
                "revision": 1, "data": {"order": [
                    "overview", "participants", "production", "materials", "discussions",
                    "history", "related"
                ], "collapsed": [], "sidebarCollapsed": True}
            })
        if path == "/api/v1/me/notifications":
            return smoke.fulfill(route, page_data({
                "id": NOTICE_ID, "orderId": ORDER_ID if self.kind == "partner" else None,
                "partnerTaskId": TASK_ID if self.kind == "partner" else None,
                "inquiryId": INQUIRY_ID if self.kind == "client" else None,
                "objectId": TASK_ID if self.kind == "partner" else INQUIRY_ID,
                "kind": "partner_task.assign" if self.kind == "partner" else "inquiry.clarify",
                "createdAt": TIMESTAMP, "read": self.read,
            }))
        if path == f"/api/v1/me/notifications/{NOTICE_ID}":
            assert method == "PATCH"
            self.read = json.loads(route.request.post_data)["read"]
            return route.fulfill(status=204, body="")
        task = {
            "id": TASK_ID, "orderId": ORDER_ID, "title": "Проверка партнёрской работы",
            "instructions": "Длинное описание " * 20,
            "requiresMaterial": True, "state": "accepted", "revision": 1,
            "deadline": None, "deadlineDate": "2030-03-15",
            "createdAt": TIMESTAMP, "updatedAt": TIMESTAMP,
        }
        inquiry = {
            "id": INQUIRY_ID, "title": "Проверка обращения", "text": "Описание обращения " * 20,
            "state": "awaiting_customer", "linkedOrderId": None, "revision": 1,
            "createdAt": TIMESTAMP,
        }
        if path == "/api/v1/partner-tasks":
            assert self.kind == "partner"
            return smoke.fulfill(route, page_data(task))
        if path == f"/api/v1/orders/{ORDER_ID}/partner-tasks/{TASK_ID}":
            assert self.kind == "partner"
            return smoke.fulfill(route, task)
        if path == f"/api/v1/orders/{ORDER_ID}/partner-tasks/{TASK_ID}/results/{DOCUMENT_ID}/reconcile":
            assert self.kind == "partner" and method == "POST"
            assert route.request.headers.get("idempotency-key")
            self.reconciled = True
            return smoke.fulfill(route, self.document())
        if path.endswith("/documents") or path.endswith("/comments"):
            if self.kind == "partner":
                assert parse_qs(parsed.query)["partnerTaskId"] == [TASK_ID]
            if path.endswith("/documents"):
                return smoke.fulfill(route, page_data(self.document()))
            return smoke.fulfill(route, page_data({
                "id": str(UUID(int=123)), "authorId": smoke.UID,
                "text": "Сообщение " * 25, "audience": self.kind,
                "revision": 1, "attachmentLinkIds": [], "createdAt": TIMESTAMP,
                "updatedAt": TIMESTAMP,
            }))
        if path == "/api/v1/inquiries":
            assert self.kind == "client"
            return smoke.fulfill(route, page_data(inquiry))
        if path == f"/api/v1/inquiries/{INQUIRY_ID}":
            assert self.kind == "client"
            return smoke.fulfill(route, inquiry)
        if path == f"/api/v1/inquiries/{INQUIRY_ID}/history":
            return smoke.fulfill(route, page_data())
        if path == "/api/v1/orders" or path == f"/api/v1/orders/{ORDER_ID}":
            assert self.kind == "client", "Partner must never fetch order projection"
            order = {k: smoke.ORDER[k] for k in (
                "id", "number", "title", "externalStatus", "deadline", "deadlineDate",
                "characteristics",
            )}
            return smoke.fulfill(route, page_data(order) if path.endswith("/orders") else order)
        route.abort()
        raise AssertionError(f"Unexpected fixture path {path}")


def check(page):
    for width in (320, 375, 768, 1024, 1440):
        smoke.check_layout(page, width)
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement !== document.body")


def login(page, kind, fixtures, initial):
    page.route("**/*", fixtures)
    page.goto(smoke.ORIGIN + "/#" + initial)
    page.get_by_label("Имя учётной записи").fill(kind)
    page.get_by_label("Пароль").fill("fixture-not-a-real-password")
    page.get_by_role("button", name="Войти", exact=True).click()


def main():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        client = browser.new_page(viewport={"width": 1440, "height": 900})
        login(client, "client", Fixtures("client"), f"orders/{ORDER_ID}")
        client.get_by_role("heading", name="Материалы", exact=True).wait_for()
        client.get_by_text("Макет-длинное-название-для-проверки-узкой-страницы.pdf").wait_for()
        client.locator(".sidebar-collapsed").wait_for()
        assert client.get_by_role("heading", name="Обсуждения").count() == 1
        assert client.get_by_role("button", name="Редактировать", exact=True).count() == 0
        check(client)
        client.evaluate("location.hash = 'inquiries'")
        client.get_by_role("heading", name="Обращения", exact=True).wait_for()
        client.get_by_role("button", name="Открыть обращение").click()
        client.get_by_role("heading", name="Проверка обращения").wait_for()
        check(client)
        client.close()

        partner = browser.new_page(viewport={"width": 1440, "height": 900})
        fixture = Fixtures("partner")
        login(partner, "partner", fixture, "tasks")
        partner.get_by_role("heading", name="Партнёрские задания").wait_for()
        assert partner.locator('a[href="#orders"]').count() == 0
        check(partner)
        partner.get_by_role("button", name="Открыть работу").click()
        partner.get_by_role("heading", name="Проверка партнёрской работы").wait_for()
        partner.get_by_role("button", name="Сверить закрепление").wait_for()
        assert partner.get_by_role("button", name="Отправить результат").is_disabled()
        check(partner)
        partner.get_by_role("button", name="Сверить закрепление").click()
        partner.get_by_text("Макет-длинное-название-для-проверки-узкой-страницы.pdf").first.wait_for()
        assert fixture.reconciled
        check(partner)
        partner.evaluate("location.hash = 'notifications'")
        partner.get_by_role("heading", name="Уведомления").wait_for()
        partner.get_by_role("button", name="Прочитано", exact=True).click()
        partner.get_by_role("button", name="Отметить непрочитанным").wait_for()
        assert fixture.read
        check(partner)
        partner.close()
        browser.close()
    print("PASS: M5/M6 client, partner, pending reconciliation, inbox, responsive WCAG")


if __name__ == "__main__":
    main()
