import type { Order, OrderStage, Scalar } from "./api";
export const ORGANIZATION_TZ = "Europe/Moscow";
export function dateLabel(date: string | null | undefined) {
  if (!date) return "Не указан";
  const parts = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date);
  if (parts) return `${parts[3]}.${parts[2]}.${parts[1]}`;
  if (!Number.isFinite(Date.parse(date))) return "Некорректная дата";
  return new Intl.DateTimeFormat("ru-RU", {
    timeZone: ORGANIZATION_TZ,
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(date));
}
export function deadlineLabel(item: Pick<Order, "deadline" | "deadlineDate">) {
  return dateLabel(item.deadlineDate ?? item.deadline);
}
export function scalarLabel(value: Scalar | undefined) {
  return value === undefined || value === null
    ? "Не заполнено"
    : typeof value === "boolean"
      ? value
        ? "Да"
        : "Нет"
      : String(value);
}
export const orderTone = (order: Order) =>
  order.blocked
    ? "warning"
    : order.archived
      ? "neutral"
      : order.state === "cancelled"
        ? "error"
        : order.state === "completed" || order.state === "delivered"
          ? "success"
          : order.state === "paused"
            ? "warning"
            : order.state === "active"
              ? "info"
              : "neutral";
export const stageNames: Record<OrderStage["state"], string> = {
  pending: "Ожидает",
  ready: "Готов к работе",
  in_progress: "В работе",
  completed: "Завершён",
  skipped: "Пропущен",
};
export const stageTone = (stage: OrderStage) =>
  stage.needsReview
    ? "warning"
    : stage.state === "completed"
      ? "success"
      : stage.state === "in_progress" || stage.state === "ready"
        ? "info"
        : "neutral";
export function hasNext(
  page: number,
  pageSize: number,
  total: number | bigint,
) {
  return BigInt(page) * BigInt(pageSize) < BigInt(total);
}
export function int64Value(raw: string): bigint | null {
  if (!raw.trim()) return null;
  if (!/^-?\d+$/.test(raw)) throw new Error("Введите целое число");
  const value = BigInt(raw);
  if (value < -(2n ** 63n) || value > 2n ** 63n - 1n)
    throw new Error("Число вне допустимого диапазона");
  return value;
}
export function toDateTimeInput(utc: string | null): string {
  if (!utc) return "";
  const parts = new Intl.DateTimeFormat("sv-SE", {
    timeZone: ORGANIZATION_TZ,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(new Date(utc));
  const map = Object.fromEntries(parts.map((p) => [p.type, p.value]));
  return `${map.year}-${map.month}-${map.day}T${map.hour}:${map.minute}`;
}
export function fromDateTimeInput(local: string): string | null {
  if (!local) return null;
  // The agreed organization timezone is Europe/Moscow (UTC+03:00).
  const date = new Date(local + ":00+03:00");
  if (!Number.isFinite(date.getTime())) throw new Error("Некорректное время");
  return date.toISOString();
}
