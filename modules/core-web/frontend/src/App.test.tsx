import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { App } from "./App";

describe("Начальный экран", () => {
  it("не показывает вымышленные заказы или фиктивную авторизацию", () => {
    const html = renderToStaticMarkup(<App />);
    expect(html).toContain("<main");
    expect(html).toContain("DA");
    expect(html).toContain("Разработка");
    expect(html).not.toContain("<form");
  });
});
