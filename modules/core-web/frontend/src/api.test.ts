import { describe, expect, it, vi } from "vitest";
import {
  ApiClient,
  ApiError,
  can,
  encodeApi,
  isSession,
  parseApi,
  type Identity,
} from "./api";

const identity: Identity = {
  user: {
    id: "user",
    kind: "employee",
    displayName: "Сотрудник",
    login: "employee",
    roleIds: [],
    enabled: true,
  },
  permissions: ["orders.read", "orders.write"],
};
const json = (data: unknown, status = 200) =>
  new Response(encodeApi(data), {
    status,
    headers: { "Content-Type": "application/json", ETag: '"rev"' },
  });
describe("Контрактный API", () => {
  it("сохраняет точный int64", () => {
    const parsed = parseApi('{"value":9223372036854775807,"small":123}') as {
      value: bigint;
      small: number;
    };
    expect(parsed.value).toBe(9223372036854775807n);
    expect(parsed.small).toBe(123);
    expect(encodeApi(parsed)).toContain("9223372036854775807");
  });
  it("повторяет тот же идемпотентный ключ при неизвестном результате записи", async () => {
    const keys: string[] = [];
    const transport: typeof fetch = vi.fn(async (_path, options) => {
      const headers = new Headers(options?.headers);
      keys.push(headers.get("Idempotency-Key")!);
      expect(headers.get("If-Match")).toBe('"previous"');
      expect(headers.get("Authorization")).toBe("Bearer fixture");
      if (keys.length === 1) throw new TypeError("disconnected");
      return json({ id: "created" });
    });
    const api = new ApiClient("fixture", undefined, transport);
    await expect(
      api.mutate(
        "PATCH",
        "/api/v1/orders/fixture",
        { title: "Заказ" },
        '"previous"',
      ),
    ).rejects.toBeInstanceOf(ApiError);
    await api.mutate(
      "PATCH",
      "/api/v1/orders/fixture",
      { title: "Заказ" },
      '"previous"',
    );
    expect(keys[0]).toBe(keys[1]);
  });
  it("не выдаёт конфликт версии за успех и начинает новый ключ при новом запросе", async () => {
    const keys: string[] = [];
    const transport: typeof fetch = vi.fn(async (_path, options) => {
      keys.push(new Headers(options?.headers).get("Idempotency-Key")!);
      if (keys.length === 1)
        return json({ code: "STALE_VERSION", message: "Конфликт" }, 412);
      return json({ id: "saved" });
    });
    const api = new ApiClient("fixture", undefined, transport);
    await expect(
      api.mutate(
        "PATCH",
        "/api/v1/orders/fixture",
        { title: "Мой ввод" },
        '"old"',
      ),
    ).rejects.toMatchObject({ status: 412 });
    await api.mutate(
      "PATCH",
      "/api/v1/orders/fixture",
      { title: "Мой ввод" },
      '"new"',
    );
    expect(keys[0]).not.toBe(keys[1]);
  });
  it("401 отзывает локальную сессию, внешняя роль не получает внутренних действий", async () => {
    const expired = vi.fn();
    const api = new ApiClient("fixture", expired, async () =>
      json({ code: "UNAUTHORIZED" }, 401),
    );
    await expect(api.get("/api/v1/orders")).rejects.toMatchObject({
      status: 401,
    });
    expect(expired).toHaveBeenCalledOnce();
    expect(
      can(
        { ...identity, user: { ...identity.user, kind: "client" } },
        "orders.write",
        true,
      ),
    ).toBe(false);
  });
  it("отвергает поддельную или просроченную сессию", () => {
    expect(isSession({})).toBe(false);
    expect(
      isSession({
        ...identity,
        accessToken: "fixture",
        expiresAt: "2000-01-01T00:00:00Z",
      }),
    ).toBe(false);
    expect(
      isSession({
        ...identity,
        accessToken: "fixture",
        expiresAt: "2999-01-01T00:00:00Z",
      }),
    ).toBe(true);
  });
});

describe("Повтор записи после перезагрузки", () => {
  it("сохраняет ключ до подтверждения результата и не смешивает пользователей", async () => {
    const values = new Map<string, string>();
    const storage = {
      getItem: (key: string) => values.get(key) ?? null,
      setItem: (key: string, value: string) => values.set(key, value),
      removeItem: (key: string) => values.delete(key),
    };
    const keys: string[] = [];
    let fail = true;
    const transport: typeof fetch = vi.fn(async (_path, options) => {
      keys.push(new Headers(options?.headers).get("Idempotency-Key")!);
      if (fail) throw new TypeError("disconnected");
      return json({ id: "created" });
    });
    const make = (actor: string) =>
      new ApiClient("fixture", undefined, transport, actor, storage);
    const body = { title: "Текст заказа не сохраняем" };
    await expect(
      make("first").mutate("POST", "/api/v1/orders", body),
    ).rejects.toBeInstanceOf(ApiError);
    expect([...values.keys()].join()).not.toContain(body.title);
    fail = false;
    await make("second").mutate("POST", "/api/v1/orders", body);
    await make("first").mutate("POST", "/api/v1/orders", body);
    expect(keys[0]).not.toBe(keys[1]);
    expect(keys[0]).toBe(keys[2]);
    expect(values.size).toBe(0);
    await make("first").mutate("POST", "/api/v1/orders", body);
    expect(keys[3]).not.toBe(keys[0]);
  });
});
