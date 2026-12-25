import { useEffect, useState, type ReactNode } from "react";
import { Button } from "@da/ui";

const keys = [
  "overview",
  "participants",
  "production",
  "history",
  "related",
  "materials",
  "discussions",
] as const;
type Key = (typeof keys)[number];
type Layout = { order: Key[]; collapsed: Key[] };
export function normalizeLayout(value: unknown): Layout {
  const shape =
    value && typeof value === "object" ? (value as Partial<Layout>) : {};
  const known = (items: unknown): Key[] =>
    Array.isArray(items)
      ? [...new Set(items.filter((k): k is Key => keys.includes(k as Key)))]
      : [];
  const order = known(shape.order);
  return {
    order: [...order, ...keys.filter((k) => !order.includes(k))],
    collapsed: known(shape.collapsed),
  };
}
export type OrderSection = { id: Key; name: string; content: ReactNode };
export function OrderLayout({
  userId,
  sections,
}: {
  userId: string;
  sections: OrderSection[];
}) {
  const storageKey = `da:order-layout:${userId}`;
  const [layout, setLayout] = useState<Layout>(() => {
    try {
      return normalizeLayout(
        JSON.parse(localStorage.getItem(storageKey) ?? "null"),
      );
    } catch {
      return normalizeLayout(null);
    }
  });
  const [customize, setCustomize] = useState(false);
  useEffect(() => {
    try {
      localStorage.setItem(storageKey, JSON.stringify(layout));
    } catch {
      /* Presentation preferences may not persist in a restricted browser. */
    }
  }, [layout, storageKey]);
  const active = layout.order.filter((k) => sections.some((s) => s.id === k));
  const move = (id: Key, offset: number) => {
    const target = active[active.indexOf(id) + offset];
    if (!target) return;
    setLayout((prev) => {
      const order = [...prev.order];
      const i = order.indexOf(id),
        j = order.indexOf(target);
      order[i] = target;
      order[j] = id;
      return { ...prev, order };
    });
  };
  return (
    <div className="stack">
      <div className="row-between">
        <span className="da-hint">Разделы карточки заказа</span>
        <Button
          aria-expanded={customize}
          onClick={() => setCustomize((v) => !v)}
        >
          {customize ? "Закрыть настройку" : "Настроить расположение"}
        </Button>
      </div>
      {customize && (
        <div className="layout-help">
          <p className="muted">
            Порядок и сворачивание сохраняются только для вашей учётной записи в
            этом браузере.
          </p>
          <Button onClick={() => setLayout(normalizeLayout(null))}>
            Восстановить порядок
          </Button>
        </div>
      )}
      {active.map((id, i) => {
        const section = sections.find((s) => s.id === id)!;
        const collapsed = layout.collapsed.includes(id);
        return (
          <section className="order-section" key={id}>
            <div className="section-controls">
              <Button
                aria-expanded={!collapsed}
                aria-controls={`order-section-${id}`}
                onClick={() =>
                  setLayout((prev) => ({
                    ...prev,
                    collapsed: collapsed
                      ? prev.collapsed.filter((k) => k !== id)
                      : [...prev.collapsed, id],
                  }))
                }
              >
                {collapsed ? "Развернуть" : "Свернуть"}: {section.name}
              </Button>
              {customize && (
                <div className="actions">
                  <Button
                    disabled={i === 0}
                    onClick={() => move(id, -1)}
                    aria-label={`Переместить раздел ${section.name} выше`}
                  >
                    Выше
                  </Button>
                  <Button
                    disabled={i === active.length - 1}
                    onClick={() => move(id, 1)}
                    aria-label={`Переместить раздел ${section.name} ниже`}
                  >
                    Ниже
                  </Button>
                </div>
              )}
            </div>
            <div id={`order-section-${id}`} hidden={collapsed}>
              {section.content}
            </div>
          </section>
        );
      })}
    </div>
  );
}
