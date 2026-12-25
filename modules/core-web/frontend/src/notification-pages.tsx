import { useState } from "react";
import { Badge, Button, EmptyState, Loading, Panel } from "@da/ui";
import {
  ApiClient,
  can,
  type Identity,
  type PageData,
  useAction,
  useRemote,
} from "./api";
import { ErrorNotice } from "./feedback";
import { dateLabel } from "./format";
import { Pager } from "./material-panels";
import type { Navigate } from "./workspace-fields";
type Notification = {
  id: string;
  orderId: string | null;
  inquiryId: string | null;
  partnerTaskId: string | null;
  kind: string;
  createdAt: string;
  read: boolean;
};
const labels: Record<string, string> = {
  "order.assignment.update": "Изменены ответственные за заказ",
  "order.deadline.update": "Изменён срок заказа",
  "order.overdue": "Срок заказа истёк",
  "comment.create": "Новое сообщение",
  "comment.edit": "Сообщение изменено",
  "comment.delete": "Сообщение удалено",
  "document.confirm": "Материал закреплён",
  "document.approval": "Решение по согласованию",
  "document.retire": "Связь с материалом снята",
  "stage.assign": "Назначен этап",
  "stage.deadline.update": "Изменён срок",
  "stage.overdue": "Этап просрочен",
  "partner_task.assign": "Назначена партнёрская работа",
  "partner_task.accept": "Работа принята",
  "partner_task.decline": "Отказ от работы",
  "partner_task.submit": "Работа сдана",
  "partner_task.review.complete": "Результат принят",
  "partner_task.review.rework": "Работа на доработке",
  "partner_task.update": "Задание изменено",
  "partner_task.deadline.update": "Изменён срок задачи",
  "partner_task.overdue": "Работа просрочена",
  "inquiry.accept": "Обращение принято",
  "inquiry.reject": "Обращение отклонено",
  "inquiry.clarify": "Запрошено уточнение",
  "inquiry.reply": "Получен ответ на обращение",
  "inquiry.link": "Обращение связано с заказом",
};
export function NotificationsPage({
  api,
  identity,
  navigate,
}: {
  api: ApiClient;
  identity: Identity;
  navigate: Navigate;
}) {
  const [page, setPage] = useState(1);
  const [unread, setUnread] = useState(false);
  const remote = useRemote<PageData<Notification>>(
    api,
    `/api/v1/me/notifications?page=${page}&pageSize=20&unread=${unread}`,
  );
  const action = useAction();
  const write = can(identity, "notifications.write");
  function change(n: Notification, read: boolean) {
    void action.run(async () => {
      await api.request(`/api/v1/me/notifications/${n.id}`, {
        method: "PATCH",
        body: { read },
      });
      remote.reload();
    });
  }
  function open(n: Notification) {
    if (n.inquiryId) navigate(`inquiries/${n.inquiryId}`);
    else if (n.partnerTaskId && n.orderId)
      navigate(`tasks/${n.orderId}/${n.partnerTaskId}`);
    else if (n.orderId) navigate(`orders/${n.orderId}`);
  }
  return (
    <div className="stack">
      <h1>Уведомления</h1>
      <Panel className="stack">
        <label className="visibility">
          <input
            type="checkbox"
            checked={unread}
            onChange={(e) => {
              setUnread(e.target.checked);
              setPage(1);
            }}
          />{" "}
          Только непрочитанные
        </label>
        {remote.loading && <Loading />}
        <ErrorNotice error={remote.error} retry={remote.reload} />
        <ErrorNotice error={action.error} />
        {remote.result && (
          <>
            {remote.result.data.data.length === 0 && (
              <EmptyState title="Нет уведомлений" />
            )}
            {remote.result.data.data.map((n) => (
              <article className="material-card" key={n.id}>
                <div className="row-between">
                  <h3>{labels[n.kind] ?? "Событие"}</h3>
                  {!n.read && <Badge tone="info">Новое</Badge>}
                </div>
                <p className="muted">{dateLabel(n.createdAt)}</p>
                <div className="actions">
                  <Button onClick={() => open(n)}>Открыть</Button>
                  {write && (
                    <Button
                      disabled={action.busy}
                      onClick={() => change(n, !n.read)}
                    >
                      {n.read ? "Отметить непрочитанным" : "Прочитано"}
                    </Button>
                  )}
                </div>
              </article>
            ))}
            <Pager
              page={page}
              total={remote.result.data.totalItems}
              setPage={setPage}
            />
          </>
        )}
      </Panel>
    </div>
  );
}
