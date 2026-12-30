import { describe, expect, it } from "vitest";
import { type Order, encodeApi } from "./api";
import { orderPayload, toForm } from "./order-editor";
import { dateLabel, fromDateTimeInput, int64Value, hasNext } from "./format";
import { stageDrafts, stagePayload } from "./stage-editor";

describe("Редакторы", () => {
  it("оставляет секунды срока, не сбрасывает типизированный int64 и не отправляет templateDefinitionId", () => {
    const order: Order = {
      id: "order",
      number: "1",
      title: "Заказ",
      externalStatus: "Черновик",
      deadline: "2027-01-01T12:23:45Z",
      deadlineDate: null,
      characteristics: [
        {
          definition: {
            id: "field",
            name: "Тираж",
            kind: "integer",
            required: true,
            visibleTo: ["internal"],
            choices: [],
            templateDefinitionId: "source",
          },
          value: 9223372036854775807n,
        },
      ],
    };
    const payload = orderPayload(toForm(order), true);
    expect(payload.deadline).toBe(order.deadline);
    expect(payload.characteristics[0]?.value).toBe(9223372036854775807n);
    expect(encodeApi(payload)).not.toContain("templateDefinitionId");
    expect(() => int64Value("9223372036854775808")).toThrow();
  });
  it("дату не переводит через UTC, точное время переводит из МСК", () => {
    expect(dateLabel("2027-01-01")).toBe("01.01.2027");
    expect(fromDateTimeInput("2027-01-01T15:00")).toBe(
      "2027-01-01T12:00:00.000Z",
    );
    expect(hasNext(1, 20, 21n)).toBe(true);
  });
  it("порядок этапов меняет позиции, сохраняя зависимости по идентичности", () => {
    const rows = stageDrafts([
      {
        id: "a",
        name: "Первый",
        externalStatus: "В работе",
        position: 0,
        required: true,
        readiness: ["manual"],
        dependsOnPositions: [],
      },
      {
        id: "b",
        name: "Второй",
        externalStatus: "В работе",
        position: 1,
        required: true,
        readiness: ["manual"],
        dependsOnPositions: [0],
      },
    ]);
    const result = stagePayload([rows[1]!, rows[0]!]);
    expect(result[0]?.dependsOnPositions).toEqual([1]);
    expect(result[1]?.dependsOnPositions).toEqual([]);
  });
});

import { normalizeLayout } from "./order-layout";
describe("Персональное расположение карточки", () => {
  it("оставляет известные блоки, убирает дубликаты и добавляет новые по умолчанию", () => {
    expect(
      normalizeLayout({
        order: ["history", "history", "bad"],
        collapsed: ["participants", "secret"],
      }),
    ).toEqual({
      order: [
        "history",
        "overview",
        "participants",
        "production",
        "materials",
        "discussions",
        "related",
      ],
      collapsed: ["participants"],
    });
  });
});

it("отклоняет цикл этапов до отправки и не меняет неизменяемые варианты списка", () => {
  const rows = stageDrafts([
    {
      id: "a",
      name: "Первый",
      externalStatus: "В работе",
      position: 0,
      required: true,
      readiness: ["manual"],
      dependsOnPositions: [1],
    },
    {
      id: "b",
      name: "Второй",
      externalStatus: "В работе",
      position: 1,
      required: true,
      readiness: ["manual"],
      dependsOnPositions: [0],
    },
  ]);
  expect(() => stagePayload(rows)).toThrow(/цикл/);
  const form = toForm({
    id: "o",
    number: "1",
    title: "Заказ",
    externalStatus: "Черновик",
    deadline: null,
    deadlineDate: null,
    characteristics: [
      {
        definition: {
          id: "field",
          name: "Материал",
          kind: "select",
          required: true,
          choices: ["Материал 1 ", "Вариант\n2"],
          visibleTo: ["internal"],
          templateDefinitionId: "source",
        },
        value: "Материал 1 ",
      },
    ],
  });
  expect(
    orderPayload(form, true).characteristics[0]?.definition.choices,
  ).toEqual(["Материал 1 ", "Вариант\n2"]);
});
