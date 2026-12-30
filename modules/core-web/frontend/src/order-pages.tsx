import { useState, type FormEvent } from "react";
import {
  Archive,
  ArrowLeft,
  Badge,
  Button,
  ChevronLeft,
  ChevronRight,
  Dialog,
  EmptyState,
  InputField,
  Loading,
  Notice,
  Panel,
  Plus,
  Search,
  SelectField,
  Table,
  TextAreaField,
} from "@da/ui";
import {
  ApiClient,
  can,
  isInternal,
  type ApiResult,
  type HistoryEvent,
  type Identity,
  type Order,
  type PageData,
  useAction,
  useRemote,
} from "./api";
import { ErrorNotice } from "./feedback";
import {
  dateLabel,
  deadlineLabel,
  hasNext,
  orderTone,
  scalarLabel,
} from "./format";
import { OrderEditor } from "./order-editor";
import { ProductionPanel } from "./production-panel";
import { OrderLayout, type OrderSection } from "./order-layout";
import { DiscussionPanel, MaterialsPanel } from "./material-panels";
import { OrderPartnerTasks } from "./partner-pages";
type Navigate = (page: string) => void;

const defaults = {
  q: "",
  archived: "false",
  sortBy: "number",
  sortOrder: "asc",
  assigneeId: "",
  clientId: "",
  partnerId: "",
  stageId: "",
};
type Filters = typeof defaults;
export function PageNav({
  page,
  total,
  pageSize,
  onPage,
}: {
  page: number;
  total: number | bigint;
  pageSize: number;
  onPage: (page: number) => void;
}) {
  return (
    <div className="pagination">
      <span>
        Найдено: {total.toString()} · Страница {page}
      </span>
      <div className="actions">
        <Button
          disabled={page <= 1}
          onClick={() => onPage(page - 1)}
          aria-label="Предыдущая страница"
        >
          <ChevronLeft aria-hidden="true" /> Назад
        </Button>
        <Button
          disabled={!hasNext(page, pageSize, total)}
          onClick={() => onPage(page + 1)}
        >
          Далее <ChevronRight aria-hidden="true" />
        </Button>
      </div>
    </div>
  );
}
function OrderStatus({ order }: { order: Order }) {
  return (
    <div className="status-list">
      <Badge tone={orderTone(order)}>{order.externalStatus}</Badge>
      {order.archived && <Badge>Архив</Badge>}
      {order.blocked && <Badge tone="warning">Заблокирован</Badge>}
      {order.overdue && <Badge tone="error">Просрочен</Badge>}
    </div>
  );
}
export function OrderList({
  api,
  identity,
  navigate,
}: {
  api: ApiClient;
  identity: Identity;
  navigate: Navigate;
}) {
  const [form, setForm] = useState<Filters>(defaults);
  const [applied, setApplied] = useState<Filters>(defaults);
  const [page, setPage] = useState(1);
  const [searchOpen, setSearchOpen] = useState(false);
  const internal = can(identity, "orders.internal.read", true);
  const query = new URLSearchParams({
    page: String(page),
    pageSize: "20",
    archived: applied.archived,
    sortBy: applied.sortBy,
    sortOrder: applied.sortOrder,
  });
  for (const name of [
    "q",
    "assigneeId",
    "clientId",
    "partnerId",
    "stageId",
  ] as const)
    if (applied[name] && (name === "q" || internal))
      query.set(name, applied[name]);
  const remote = useRemote<PageData<Order>>(
    api,
    can(identity, "orders.read") ? `/api/v1/orders?${query}` : null,
  );
  const apply = (e: FormEvent) => {
    e.preventDefault();
    setApplied(form);
    setPage(1);
  };
  const patch = (key: keyof Filters, value: string) =>
    setForm((f) => ({ ...f, [key]: value }));
  return (
    <div className="stack">
      <header className="page-heading">
        <div>
          <p className="eyebrow">
            {isInternal(identity) ? "Производство" : "Кабинет"}
          </p>
          <h1>Заказы</h1>
          <p className="muted">Поиск, сроки и состояние доступных заказов.</p>
        </div>
        {can(identity, "orders.write", true) && (
          <Button variant="primary" onClick={() => navigate("orders/new")}>
            <Plus aria-hidden="true" /> Создать заказ
          </Button>
        )}
      </header>
      {!can(identity, "orders.read") ? (
        <Notice tone="warning" title="Нет доступа">
          Право просмотра заказов не назначено.
        </Notice>
      ) : (
        <>
          <Panel>
            <form className="stack" onSubmit={apply}>
              <div className="filter-grid">
                <InputField
                  id="order-search"
                  label="Поиск"
                  placeholder="Номер или название заказа"
                  value={form.q}
                  maxLength={256}
                  onChange={(e) => patch("q", e.target.value)}
                />
                <SelectField
                  id="order-archive-filter"
                  label="Раздел"
                  value={form.archived}
                  onChange={(e) => patch("archived", e.target.value)}
                >
                  <option value="false">Активные заказы</option>
                  <option value="true">Архив</option>
                </SelectField>
                <SelectField
                  id="order-sort"
                  label="Сортировка"
                  value={form.sortBy}
                  onChange={(e) => patch("sortBy", e.target.value)}
                >
                  <option value="number">По номеру</option>
                  <option value="createdAt">По дате создания</option>
                  <option value="updatedAt">По изменению</option>
                  <option value="deadline">По сроку</option>
                </SelectField>
                <SelectField
                  id="order-sort-order"
                  label="Порядок"
                  value={form.sortOrder}
                  onChange={(e) => patch("sortOrder", e.target.value)}
                >
                  <option value="asc">По возрастанию</option>
                  <option value="desc">По убыванию</option>
                </SelectField>
              </div>
              {internal && (
                <>
                  <Button
                    aria-expanded={searchOpen}
                    onClick={() => setSearchOpen((v) => !v)}
                  >
                    {searchOpen ? "Скрыть" : "Дополнительные"} фильтры
                  </Button>
                  {searchOpen && (
                    <div className="form-grid">
                      <InputField
                        id="filter-assignee"
                        label="ID ответственного"
                        value={form.assigneeId}
                        onChange={(e) => patch("assigneeId", e.target.value)}
                      />
                      <InputField
                        id="filter-client"
                        label="ID клиента"
                        value={form.clientId}
                        onChange={(e) => patch("clientId", e.target.value)}
                      />
                      <InputField
                        id="filter-partner"
                        label="ID партнёра"
                        value={form.partnerId}
                        onChange={(e) => patch("partnerId", e.target.value)}
                      />
                      <InputField
                        id="filter-stage"
                        label="ID этапа"
                        value={form.stageId}
                        onChange={(e) => patch("stageId", e.target.value)}
                      />
                    </div>
                  )}
                </>
              )}
              <div className="actions">
                <Button variant="primary" type="submit">
                  <Search aria-hidden="true" /> Найти
                </Button>
                {internal && (
                  <Button
                    onClick={() => {
                      setForm({ ...form, assigneeId: identity.user.id });
                      setApplied({ ...form, assigneeId: identity.user.id });
                      setPage(1);
                    }}
                  >
                    Мои заказы
                  </Button>
                )}
                <Button
                  onClick={() => {
                    setForm(defaults);
                    setApplied(defaults);
                    setPage(1);
                  }}
                >
                  Сбросить фильтры
                </Button>
              </div>
            </form>
          </Panel>
          <Panel className="results-panel">
            {remote.loading ? (
              <Loading />
            ) : remote.error ? (
              <ErrorNotice error={remote.error} retry={remote.reload} />
            ) : remote.result && remote.result.data.data.length ? (
              <>
                <div className="desktop-table">
                  <Table
                    caption="Доступные заказы"
                    headers={[
                      "Номер",
                      "Название",
                      "Состояние",
                      "Срок",
                      "Действия",
                    ]}
                  >
                    {remote.result.data.data.map((order) => (
                      <tr key={order.id}>
                        <td className="mono">{order.number}</td>
                        <td>
                          <a href={`#orders/${order.id}`}>{order.title}</a>
                        </td>
                        <td>
                          <OrderStatus order={order} />
                        </td>
                        <td>{deadlineLabel(order)}</td>
                        <td>
                          <Button
                            onClick={() => navigate(`orders/${order.id}`)}
                          >
                            Открыть
                          </Button>
                        </td>
                      </tr>
                    ))}
                  </Table>
                </div>
                <div className="mobile-list">
                  {remote.result.data.data.map((order) => (
                    <article className="order-list-card" key={order.id}>
                      <div className="row-between">
                        <span className="mono">{order.number}</span>
                        <OrderStatus order={order} />
                      </div>
                      <h3>
                        <a href={`#orders/${order.id}`}>{order.title}</a>
                      </h3>
                      <p className="muted">Срок: {deadlineLabel(order)}</p>
                      <Button onClick={() => navigate(`orders/${order.id}`)}>
                        Открыть заказ
                      </Button>
                    </article>
                  ))}
                </div>
              </>
            ) : (
              <EmptyState title="Заказы не найдены">
                Проверьте фильтры или создайте заказ, если у вас есть
                соответствующее право.
              </EmptyState>
            )}
            {remote.result && (
              <PageNav
                page={page}
                total={remote.result.data.totalItems}
                pageSize={20}
                onPage={setPage}
              />
            )}
          </Panel>
        </>
      )}
    </div>
  );
}

const actionLabels: Record<string, string> = {
  "order.create": "Заказ создан",
  "order.copy": "Заказ скопирован",
  "order.update": "Заказ изменён",
  "order.participants.replace": "Участники изменены",
  "order.archive": "Заказ архивирован",
  "order.delete": "Черновик удалён",
  "order.workflow.apply": "Процесс назначен",
  "order.stages.replace": "Процесс изменён",
  "order.start": "Заказ начат",
  "order.pause": "Заказ приостановлен",
  "order.resume": "Работа возобновлена",
  "order.complete": "Заказ завершён",
  "order.deliver": "Заказ выдан",
  "order.cancel": "Заказ отменён",
  "order.reopen": "Заказ возвращён на доработку",
  "order.block": "Заказ заблокирован",
  "order.unblock": "Заказ разблокирован",
  "stage.start": "Этап начат",
  "stage.complete": "Этап завершён",
  "stage.skip": "Этап пропущен",
  "stage.rework": "Этап возвращён на доработку",
  "stage.assign": "Назначен исполнитель",
  "stage.accept": "Назначение принято",
  "stage.refuse": "Отказ от назначения",
  "stage.claim": "Этап взят в работу",
  "stage.deadline.update": "Срок этапа изменён",
  "order.correction.create": "Создан корректирующий заказ",
  "order.correction.link": "Связан корректирующий заказ",
};
const changeLabels: Record<string, string> = {
  state: "Состояние",
  deadline: "Точный срок",
  deadlineDate: "Календарный срок",
  blockedAt: "Блокировка",
  assigneeId: "Ответственный",
  accepted: "Принятие",
};
function HistoryPanel({
  api,
  id,
  refresh,
}: {
  api: ApiClient;
  id: string;
  refresh: number;
}) {
  const [page, setPage] = useState(1);
  const remote = useRemote<PageData<HistoryEvent>>(
    api,
    `/api/v1/orders/${id}/history?page=${page}&pageSize=20`,
  );
  // The key of HistoryPanel is refreshed after confirmed actions.
  return (
    <Panel>
      <div className="row-between">
        <h2>История</h2>
        <Button onClick={remote.reload}>Обновить</Button>
      </div>
      {remote.loading ? (
        <Loading />
      ) : remote.error ? (
        <ErrorNotice error={remote.error} retry={remote.reload} />
      ) : remote.result?.data.data.length ? (
        <ol className="history-list" data-refresh={refresh}>
          {remote.result.data.data.map((event) => (
            <li key={event.id}>
              <strong>{actionLabels[event.action] ?? event.action}</strong>
              <p className="muted">{dateLabel(event.createdAt)}</p>
              <p className="da-hint identifier">Исполнитель: {event.actorId}</p>
              {event.reason && <p>Причина: {event.reason}</p>}
              {event.relatedOrderId && (
                <a href={`#orders/${event.relatedOrderId}`}>Связанный заказ</a>
              )}
              {event.changes &&
                Object.entries(event.changes).map(([field, value]) => (
                  <p key={field}>
                    {changeLabels[field] ?? field}: {scalarLabel(value.before)}{" "}
                    → {scalarLabel(value.after)}
                  </p>
                ))}
              {event.stageChanges?.map((stage) => (
                <div key={stage.stageId}>
                  <strong>{stage.stageName}</strong>
                  {Object.entries(stage.changes).map(([field, value]) => (
                    <p key={field}>
                      {changeLabels[field] ?? field}:{" "}
                      {scalarLabel(value.before)} → {scalarLabel(value.after)}
                    </p>
                  ))}
                </div>
              ))}
            </li>
          ))}
        </ol>
      ) : (
        <EmptyState title="История пока пуста" />
      )}
      {remote.result && (
        <PageNav
          page={page}
          total={remote.result.data.totalItems}
          pageSize={20}
          onPage={setPage}
        />
      )}
    </Panel>
  );
}
function ParticipantEditor({
  api,
  order,
  etag,
  identity,
  onChanged,
}: {
  api: ApiClient;
  order: Order;
  etag: string | null;
  identity: Identity;
  onChanged: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [client, setClient] = useState(order.clientId ?? "");
  const [partners, setPartners] = useState((order.partnerIds ?? []).join("\n"));
  const [assignees, setAssignees] = useState(
    (order.assigneeIds ?? []).join("\n"),
  );
  const [notice, setNotice] = useState(false);
  const action = useAction();
  const members = (text: string, kind: string) =>
    text
      .split("\n")
      .map((v) => v.trim())
      .filter(Boolean)
      .map((userId) => ({ userId, kind }));
  const writable =
    can(identity, "orders.participants.manage", true) &&
    !order.archived &&
    !order.blocked &&
    !!etag;
  return (
    <Panel>
      <div className="row-between">
        <h2>Участники</h2>
        {writable && (
          <Button onClick={() => setOpen((v) => !v)} aria-expanded={open}>
            {open ? "Свернуть" : "Управлять участниками"}
          </Button>
        )}
      </div>
      {notice && <Notice tone="success">Состав участников обновлён.</Notice>}
      <dl className="details-grid">
        <div>
          <dt>Клиент</dt>
          <dd className="identifier">{order.clientId ?? "Не назначен"}</dd>
        </div>
        <div>
          <dt>Партнёры</dt>
          <dd className="identifier">
            {order.partnerIds?.join("\n") || "Не назначены"}
          </dd>
        </div>
        <div>
          <dt>Ответственные</dt>
          <dd className="identifier">
            {order.assigneeIds?.join("\n") || "Не назначены"}
          </dd>
        </div>
      </dl>
      {open && writable && (
        <form
          className="stack"
          onSubmit={(e) => {
            e.preventDefault();
            void action.run(async () => {
              await api.mutate(
                "PUT",
                `/api/v1/orders/${order.id}/participants`,
                [
                  ...(client.trim()
                    ? [{ userId: client.trim(), kind: "client" }]
                    : []),
                  ...members(partners, "partner"),
                  ...members(assignees, "employee"),
                ],
                etag,
              );
              setNotice(true);
              setOpen(false);
              onChanged();
            });
          }}
        >
          <ErrorNotice error={action.error} />
          <InputField
            id="member-client"
            label="ID клиента"
            value={client}
            onChange={(e) => setClient(e.target.value)}
          />
          <TextAreaField
            id="member-partners"
            label="ID партнёров"
            hint="Один идентификатор на строку; система проверит тип и активность пользователя."
            value={partners}
            onChange={(e) => setPartners(e.target.value)}
          />
          <TextAreaField
            id="member-assignees"
            label="ID сотрудников"
            hint="Один идентификатор на строку."
            value={assignees}
            onChange={(e) => setAssignees(e.target.value)}
          />
          <Button variant="primary" type="submit" disabled={action.busy}>
            Сохранить участников
          </Button>
        </form>
      )}
    </Panel>
  );
}
export function OrderDetail({
  api,
  identity,
  id,
  navigate,
}: {
  api: ApiClient;
  identity: Identity;
  id: string;
  navigate: Navigate;
}) {
  const remote = useRemote<Order>(
    api,
    can(identity, "orders.read") ? `/api/v1/orders/${id}` : null,
  );
  const [editor, setEditor] = useState(false);
  const [updated, setUpdated] = useState<ApiResult<Order> | null>(null);
  const [refresh, setRefresh] = useState(0);
  const [confirm, setConfirm] = useState<"archive" | "delete" | "copy" | null>(
    null,
  );
  const [copyTitle, setCopyTitle] = useState("");
  const [copyFields, setCopyFields] = useState<string[]>(["title"]);
  const action = useAction();
  const result = updated ?? remote.result;
  const order = result?.data;
  function changed() {
    setRefresh((v) => v + 1);
    setUpdated(null);
    remote.reload();
  }
  const save = (value: ApiResult<Order>, close: boolean) => {
    setUpdated(value);
    if (close) {
      setEditor(false);
      setRefresh((r) => r + 1);
    }
  };
  const perform = async () => {
    if (!order || !result) return;
    const base = `/api/v1/orders/${id}`;
    const mode = confirm;
    await action.run(async () => {
      if (mode === "archive") {
        const next = await api.mutate<Order>(
          "POST",
          base + "/archive",
          undefined,
          result.etag,
        );
        setUpdated(next);
        setRefresh((r) => r + 1);
      } else if (mode === "delete") {
        await api.mutate("DELETE", base, undefined, result.etag);
        navigate("orders");
      } else if (mode === "copy") {
        const next = await api.mutate<Order>("POST", base + "/copy", {
          fields: copyFields,
          ...(copyTitle.trim() ? { title: copyTitle } : {}),
        });
        navigate(`orders/${next.data.id}`);
      }
      setConfirm(null);
    });
  };
  if (!can(identity, "orders.read"))
    return <Notice tone="warning">Нет права на просмотр заказа.</Notice>;
  if (!order || !result)
    return remote.loading ? (
      <Loading />
    ) : (
      <ErrorNotice error={remote.error} retry={remote.reload} />
    );
  if (editor)
    return (
      <div className="stack">
        <p className="eyebrow">{order.number} · Редактирование</p>
        <OrderEditor
          api={api}
          initial={result}
          onSaved={save}
          onCancel={() => setEditor(false)}
        />
      </div>
    );
  const full = order.state !== undefined;
  const canEdit =
    can(identity, "orders.write", true) &&
    full &&
    !order.archived &&
    !order.blocked;
  const sections: OrderSection[] = [
    {
      id: "overview",
      name: "Сведения",
      content: (
        <Panel>
          <h2>Сведения о заказе</h2>
          <dl className="details-grid">
            <div>
              <dt>Номер</dt>
              <dd className="mono">{order.number}</dd>
            </div>
            <div>
              <dt>Срок</dt>
              <dd>{deadlineLabel(order)}</dd>
            </div>
            {order.source && (
              <div>
                <dt>Источник</dt>
                <dd>{order.source}</dd>
              </div>
            )}
            {order.updatedAt && (
              <div>
                <dt>Изменён</dt>
                <dd>{dateLabel(order.updatedAt)}</dd>
              </div>
            )}
          </dl>
          {order.description && (
            <div className="description">
              <h3>Описание</h3>
              <p>{order.description}</p>
            </div>
          )}
          <h3>Характеристики</h3>
          {order.characteristics.length ? (
            <dl className="details-grid">
              {order.characteristics.map((c) => (
                <div key={c.definition.id}>
                  <dt>{c.definition.name}</dt>
                  <dd>{scalarLabel(c.value)}</dd>
                </div>
              ))}
            </dl>
          ) : (
            <p className="muted">Нет доступных характеристик.</p>
          )}
        </Panel>
      ),
    },
  ];
  if (full)
    sections.push({
      id: "participants",
      name: "Участники",
      content: (
        <div className="stack">
          <ParticipantEditor
            key={order.id + result.etag}
            api={api}
            order={order}
            etag={result.etag}
            identity={identity}
            onChanged={changed}
          />
          {can(identity, "orders.partner_tasks.read", true) && (
            <OrderPartnerTasks
              api={api}
              identity={identity}
              order={order}
              navigate={navigate}
            />
          )}
        </div>
      ),
    });
  if (full && can(identity, "orders.internal.read", true))
    sections.push({
      id: "production",
      name: "Этапы",
      content: (
        <ProductionPanel
          key={order.id + refresh}
          api={api}
          order={order}
          etag={result.etag}
          identity={identity}
          onChanged={changed}
          navigate={navigate}
        />
      ),
    });
  if (full && can(identity, "orders.history.read", true))
    sections.push({
      id: "history",
      name: "История",
      content: (
        <HistoryPanel key={refresh} api={api} id={id} refresh={refresh} />
      ),
    });
  if (can(identity, "orders.documents.read"))
    sections.push({
      id: "materials",
      name: "Материалы",
      content: (
        <MaterialsPanel
          api={api}
          identity={identity}
          order={order}
          onChanged={changed}
        />
      ),
    });
  if (can(identity, "comments.read"))
    sections.push({
      id: "discussions",
      name: "Обсуждения",
      content: (
        <DiscussionPanel
          api={api}
          identity={identity}
          order={order}
          onChanged={changed}
        />
      ),
    });
  return (
    <div className="stack">
      <header className="page-heading">
        <div>
          <a href="#orders" className="back-link">
            <ArrowLeft aria-hidden="true" /> Все заказы
          </a>
          <p className="eyebrow mono">{order.number}</p>
          <h1>{order.title}</h1>
          <OrderStatus order={order} />
        </div>
        <div className="actions">
          {canEdit && (
            <Button variant="primary" onClick={() => setEditor(true)}>
              Редактировать
            </Button>
          )}
          {can(identity, "orders.write", true) && (
            <Button
              onClick={() => {
                setCopyTitle("");
                setCopyFields(["title"]);
                setConfirm("copy");
              }}
            >
              Копировать
            </Button>
          )}
          {can(identity, "orders.archive", true) && full && !order.archived && (
            <Button onClick={() => setConfirm("archive")}>
              <Archive aria-hidden="true" /> В архив
            </Button>
          )}
          {can(identity, "orders.delete", true) &&
            full &&
            order.state === "draft" && (
              <Button variant="danger" onClick={() => setConfirm("delete")}>
                Удалить черновик
              </Button>
            )}
        </div>
      </header>
      <ErrorNotice error={remote.error} retry={changed} />
      <OrderLayout sections={sections} />
      <Dialog
        open={confirm !== null}
        title={
          confirm === "archive"
            ? "Архивировать заказ?"
            : confirm === "delete"
              ? "Удалить черновик?"
              : "Копировать заказ"
        }
        onCancel={() => setConfirm(null)}
        busy={action.busy}
      >
        <ErrorNotice error={action.error} />
        {confirm === "archive" && (
          <p>
            История, связи и материалы сохранятся. Заказ будет доступен в
            архиве.
          </p>
        )}
        {confirm === "delete" && (
          <p>
            Сервер проверит, что это допустимый черновик без защищённых связей.
            Номер повторно не используется.
          </p>
        )}
        {confirm === "copy" && (
          <div className="stack">
            <InputField
              id="copy-title"
              label="Новое название (необязательно)"
              value={copyTitle}
              maxLength={256}
              onChange={(e) => setCopyTitle(e.target.value)}
            />
            <fieldset className="visibility">
              <legend>Копировать</legend>
              {[
                ["title", "Название"],
                ["description", "Описание"],
                ["source", "Источник"],
                ["deadline", "Срок"],
                ["characteristics", "Характеристики"],
                ["participants", "Участники"],
              ]
                .filter(
                  ([key]) =>
                    key === "title" ||
                    key === "deadline" ||
                    (full &&
                      (key !== "participants" ||
                        can(identity, "orders.participants.manage", true))),
                )
                .map(([key, label]) => (
                  <label key={key}>
                    <input
                      type="checkbox"
                      checked={copyFields.includes(key!)}
                      onChange={(e) =>
                        setCopyFields((f) =>
                          e.target.checked
                            ? [...f, key!]
                            : f.filter((x) => x !== key),
                        )
                      }
                    />
                    {label}
                  </label>
                ))}
            </fieldset>
            <p className="da-hint">
              Новый номер, история, материалы и согласования не наследуются.
            </p>
          </div>
        )}
        <div className="actions">
          <Button
            variant={confirm === "delete" ? "danger" : "primary"}
            disabled={action.busy}
            onClick={() => void perform()}
          >
            {confirm === "archive"
              ? "Архивировать"
              : confirm === "delete"
                ? "Удалить"
                : "Создать копию"}
          </Button>
          <Button onClick={() => setConfirm(null)} disabled={action.busy}>
            Отмена
          </Button>
        </div>
      </Dialog>
    </div>
  );
}
export function NewOrder({
  api,
  identity,
  navigate,
}: {
  api: ApiClient;
  identity: Identity;
  navigate: Navigate;
}) {
  return can(identity, "orders.write", true) ? (
    <div className="stack">
      <a href="#orders" className="back-link">
        <ArrowLeft aria-hidden="true" /> Все заказы
      </a>
      <h1>Создание заказа</h1>
      <OrderEditor
        api={api}
        onSaved={(result) => navigate(`orders/${result.data.id}`)}
        onCancel={() => navigate("orders")}
      />
    </div>
  ) : (
    <Notice tone="warning">Нет права создавать заказы.</Notice>
  );
}
