import { Button, Notice } from "@da/ui";
import { ApiError } from "./api";

export function ErrorNotice({
  error,
  retry,
}: {
  error: unknown;
  retry?: () => void;
}) {
  if (!error) return null;
  const message =
    error instanceof Error ? error.message : "Не удалось выполнить операцию.";
  const conflict = error instanceof ApiError && error.status === 412;
  const title = conflict
    ? "Данные изменились"
    : error instanceof ApiError && error.status === 403
      ? "Нет доступа"
      : "Не удалось выполнить операцию";
  return (
    <Notice tone={conflict ? "warning" : "error"} title={title}>
      <p>{message}</p>
      {error instanceof ApiError && error.requestId && (
        <p className="da-hint">Номер запроса: {error.requestId}</p>
      )}
      {conflict && (
        <p>
          Введённые данные сохранены на экране. Обновление не перезапишет их
          автоматически.
        </p>
      )}
      {retry && <Button onClick={retry}>Повторить запрос</Button>}
    </Notice>
  );
}
