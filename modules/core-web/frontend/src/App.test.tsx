import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { App } from "./App";

describe("Начальный экран", () => {
  it("предлагает реальный вход, не показывает вымышленные заказы", () => {
    const html = renderToStaticMarkup(<App />);
    expect(html).toContain("DA");
    expect(html).toContain("Вход в систему");
    expect(html).toMatch(/autocomplete="current-password"/i);
    expect(html).not.toContain("Создать заказ");
    expect(html).not.toContain("admin123");
  });
});

import { Workspace } from "./App";
import { ApiClient, type Identity } from "./api";

describe("Ролевые рабочие пространства", () => {
  it("внешнему заказчику не выводится внутреннее меню даже при лишних глобальных правах", () => {
    const identity: Identity = {
      user: {
        id: "customer",
        login: "customer",
        displayName: "Покупатель",
        kind: "client",
        enabled: true,
        roleIds: [],
      },
      permissions: [
        "orders.read",
        "orders.internal.read",
        "orders.write",
        "workflows.read",
        "intake.read",
        "audit.read",
        "files.read",
      ],
    };
    const html = renderToStaticMarkup(
      <Workspace
        api={new ApiClient()}
        identity={identity}
        onLogout={() => {}}
        refresh={() => {}}
      />,
    );
    expect(html).toContain("Профиль");
    expect(html).toContain('href="#orders"');
    expect(html).not.toContain('href="#settings"');
    expect(html).not.toContain('href="#intake"');
    expect(html).not.toContain("Создать заказ");
  });
});
