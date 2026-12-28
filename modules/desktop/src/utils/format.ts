import type { OrderState, StageState } from '../types';

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  const dd = String(d.getDate()).padStart(2, '0');
  const mm = String(d.getMonth() + 1).padStart(2, '0');
  const yyyy = d.getFullYear();
  return `${dd}.${mm}.${yyyy}`;
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  const hh = String(d.getHours()).padStart(2, '0');
  const min = String(d.getMinutes()).padStart(2, '0');
  return `${formatDate(iso)} ${hh}:${min}`;
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '0 КБ';
  if (bytes >= 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} ГБ`;
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} МБ`;
  return `${Math.max(0.1, bytes / 1024).toFixed(1)} КБ`;
}

export async function sha256Blob(blob: Blob): Promise<string> {
  const buffer = await blob.arrayBuffer();
  const digest = await crypto.subtle.digest('SHA-256', buffer);
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('');
}

export const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

export function fileFormatLabel(name: string, mediaType?: string | null): string {
  const dot = name.lastIndexOf('.');
  if (dot > 0 && dot < name.length - 1) {
    return name.slice(dot + 1).toUpperCase();
  }
  if (mediaType) {
    const slash = mediaType.indexOf('/');
    return (slash >= 0 ? mediaType.slice(slash + 1) : mediaType).toUpperCase();
  }
  return 'ФАЙЛ';
}

export function visibilityLabel(visibility: string): string {
  return visibility === 'external' ? 'Виден клиенту' : 'Только сотрудники';
}

export function orderStateLabel(state: OrderState | undefined): string {
  const map: Record<OrderState, string> = {
    draft: 'Черновик',
    active: 'В работе',
    paused: 'На паузе',
    completed: 'Завершён',
    delivered: 'Выдан',
    cancelled: 'Отменён'
  };
  return state ? map[state] || state : '—';
}

export function stageStateLabel(state: StageState | undefined): string {
  const map: Record<StageState, string> = {
    pending: 'Ожидает',
    ready: 'Готов к запуску',
    in_progress: 'В работе',
    completed: 'Завершён',
    skipped: 'Пропущен'
  };
  return state ? map[state] || state : '—';
}

export function historyActionLabel(action: string | undefined): string {
  const map: Record<string, string> = {
    'order.create': 'Заказ создан',
    'order.copy': 'Заказ скопирован',
    'order.update': 'Заказ обновлён',
    'order.participants.replace': 'Состав участников обновлён',
    'order.archive': 'Заказ перенесён в архив',
    'order.delete': 'Черновик удалён',
    'order.workflow.apply': 'Назначен шаблон этапов',
    'order.stages.replace': 'Этапы заказа изменены',
    'order.start': 'Заказ запущен в работу',
    'order.pause': 'Заказ приостановлен',
    'order.resume': 'Работа по заказу возобновлена',
    'order.complete': 'Заказ завершён',
    'order.deliver': 'Заказ выдан клиенту',
    'order.cancel': 'Заказ отменён',
    'order.reopen': 'Заказ возвращён в работу',
    'order.block': 'Заказ заблокирован',
    'order.unblock': 'Блокировка снята',
    'stage.start': 'Этап запущен',
    'stage.complete': 'Этап завершён',
    'stage.skip': 'Этап пропущен',
    'stage.rework': 'Этап возвращён на доработку',
    'stage.assign': 'Назначен ответственный этапа',
    'stage.accept': 'Этап принят в работу',
    'stage.refuse': 'Отказ от назначения этапа',
    'stage.claim': 'Этап взят в работу',
    'stage.deadline.update': 'Изменён срок этапа'
  };
  return action ? map[action] || action : 'Изменение';
}
