import { useState, type ReactNode } from "react";
import { Button } from "@da/ui";
import {
  blocks as keys,
  usePreferences,
  type Block as Key,
} from "./preferences";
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
export function OrderLayout({ sections }: { sections: OrderSection[] }) {
  const preference = usePreferences();
  const [temporary, setTemporary] = useState<Layout | null>(null);
  const layout = preference.editable
    ? normalizeLayout(preference.value)
    : (temporary ?? normalizeLayout(preference.value));
  const setLayout = (next: Layout | ((before: Layout) => Layout)) => {
    const value = typeof next === "function" ? next(layout) : next;
    if (preference.editable) preference.save({ ...preference.value, ...value });
    else setTemporary(value);
  };
  const [customize, setCustomize] = useState(false);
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
            {preference.editable
              ? "Порядок и сворачивание сохраняются для вашей учётной записи на сервере."
              : "Настройки действуют только до закрытия страницы; нет доступа к серверному сохранению."}
          </p>
          <Button
            disabled={preference.busy}
            onClick={() => setLayout(normalizeLayout(null))}
          >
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
                disabled={preference.busy}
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
                    disabled={i === 0 || preference.busy}
                    onClick={() => move(id, -1)}
                    aria-label={`Переместить раздел ${section.name} выше`}
                  >
                    Выше
                  </Button>
                  <Button
                    disabled={i === active.length - 1 || preference.busy}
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
