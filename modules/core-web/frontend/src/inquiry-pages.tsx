import { useState, type FormEvent } from "react";
import { Badge, Button, EmptyState, Loading, Notice, Panel } from "@da/ui";
import {
  ApiClient,
  can,
  isInternal,
  type Identity,
  type Order,
  type PageData,
  useAction,
  useRemote,
} from "./api";
import { ErrorNotice } from "./feedback";
import { dateLabel } from "./format";
import { Pager } from "./material-panels";
import { Input, Select, Text, type Navigate } from "./workspace-fields";

type State = "new" | "accepted" | "awaiting_customer" | "rejected" | "linked";
type Inquiry = {
  id: string;
  title: string;
  text: string;
  state: State;
  customerId?: string;
  assigneeId?: string | null;
  linkedOrderId: string | null;
  revision: number | bigint;
  createdAt: string;
};
type History = {
  id: string;
  revision: number | bigint;
  actorKind: string;
  action: string;
  text: string | null;
  state: State;
  createdAt: string;
};
type Common = { api: ApiClient; identity: Identity; navigate: Navigate };
const labels: Record<State, string> = {
  new: "Новое",
  accepted: "Принято",
  awaiting_customer: "Ожидает уточнения",
  rejected: "Отклонено",
  linked: "Связано с заказом",
};
const tag = (item: Inquiry) => `"${item.id}:${item.revision}"`;
export function InquiriesPage({ api, identity, navigate }: Common) {
  const [page, setPage] = useState(1);
  const [state, setState] = useState("");
  const [adding, setAdding] = useState(false);
  const [title, setTitle] = useState("");
  const [text, setText] = useState("");
  const remote = useRemote<PageData<Inquiry>>(
    api,
    `/api/v1/inquiries?page=${page}&pageSize=20${state ? "&state=" + state : ""}`,
  );
  const action = useAction();
  function submit(e: FormEvent) {
    e.preventDefault();
    void action.run(async () => {
      const saved = await api.mutate<Inquiry>("POST", "/api/v1/inquiries", {
        title,
        text,
      });
      setAdding(false);
      navigate(`inquiries/${saved.data.id}`);
    });
  }
  return (
    <div className="stack">
      <header className="page-heading">
        <h1>Обращения</h1>
        {identity.user.kind === "client" &&
          can(identity, "inquiries.write") && (
            <Button onClick={() => setAdding(!adding)}>Новое обращение</Button>
          )}
      </header>
      {adding && (
        <Panel>
          <form className="stack" onSubmit={submit}>
            <h2>Обращение до оформления заказа</h2>
            <Input
              label="Тема"
              value={title}
              maxLength={256}
              onChange={(e) => setTitle(e.target.value)}
              required
            />
            <Text
              label="Что нужно сделать?"
              value={text}
              maxLength={10000}
              onChange={(e) => setText(e.target.value)}
              required
            />
            <ErrorNotice error={action.error} />
            <Button
              type="submit"
              disabled={action.busy || !title.trim() || !text.trim()}
            >
              Отправить обращение
            </Button>
          </form>
        </Panel>
      )}
      <Panel className="stack">
        <Select
          label="Состояние"
          value={state}
          onChange={(e) => {
            setState(e.target.value);
            setPage(1);
          }}
        >
          <option value="">Все обращения</option>
          {Object.entries(labels).map(([v, n]) => (
            <option key={v} value={v}>
              {n}
            </option>
          ))}
        </Select>
        {remote.loading && <Loading />}
        <ErrorNotice error={remote.error} retry={remote.reload} />
        {remote.result && (
          <>
            {remote.result.data.data.length === 0 && (
              <EmptyState title="Нет обращений">
                Новые обращения появятся здесь.
              </EmptyState>
            )}
            {remote.result.data.data.map((i) => (
              <article className="material-card" key={i.id}>
                <div className="row-between">
                  <h3>{i.title}</h3>
                  <Badge>{labels[i.state]}</Badge>
                </div>
                <p className="muted">{dateLabel(i.createdAt)}</p>
                <Button onClick={() => navigate(`inquiries/${i.id}`)}>
                  Открыть обращение
                </Button>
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
export function InquiryDetail({
  api,
  identity,
  navigate,
  id,
}: Common & { id: string }) {
  const path = `/api/v1/inquiries/${id}`;
  const remote = useRemote<Inquiry>(api, path);
  const [question, setQuestion] = useState("");
  const [linking, setLinking] = useState(false);
  const [orderId, setOrderId] = useState("");
  const [orderPage, setOrderPage] = useState(1);
  const [historyPage, setHistoryPage] = useState(1);
  const orders = useRemote<PageData<Order>>(
    api,
    linking ? `/api/v1/orders?page=${orderPage}&pageSize=20` : null,
  );
  const history = useRemote<PageData<History>>(
    api,
    path + `/history?page=${historyPage}&pageSize=20`,
  );
  const action = useAction();
  const item = remote.result?.data;
  if (!item)
    return remote.loading ? (
      <Loading />
    ) : (
      <ErrorNotice error={remote.error} retry={remote.reload} />
    );
  const staff =
    isInternal(identity) &&
    (can(identity, "inquiries.triage") ||
      can(identity, "inquiries.manage_all"));
  const client =
    identity.user.kind === "client" && can(identity, "inquiries.write");
  function perform(name: string, extra: Record<string, unknown> = {}) {
    void action.run(async () => {
      await api.mutate(
        "POST",
        path + "/actions",
        { action: name, ...extra },
        tag(item!),
      );
      setQuestion("");
      setLinking(false);
      remote.reload();
      history.reload();
    });
  }
  return (
    <div className="stack">
      <Button onClick={() => navigate("inquiries")}>К обращениям</Button>
      <header className="page-heading">
        <h1>{item.title}</h1>
        <Badge>{labels[item.state]}</Badge>
      </header>
      <Panel className="stack">
        <h2>Обращение клиента</h2>
        <p className="comment-body">{item.text}</p>
        {item.customerId && staff && (
          <p className="muted">
            Подтверждённый клиент:{" "}
            <span className="mono">{item.customerId}</span>
          </p>
        )}
        {item.linkedOrderId && (
          <Button onClick={() => navigate(`orders/${item.linkedOrderId}`)}>
            Открыть связанный заказ
          </Button>
        )}
        {staff && item.state === "new" && (
          <Button disabled={action.busy} onClick={() => perform("accept")}>
            Принять обращение
          </Button>
        )}
        {((staff && !["rejected", "linked"].includes(item.state)) ||
          (client && item.state === "awaiting_customer")) && (
          <>
            <Text
              label={
                client ? "Ответ на уточнение" : "Вопрос или причина отклонения"
              }
              value={question}
              maxLength={10000}
              onChange={(e) => setQuestion(e.target.value)}
            />
            <div className="actions">
              {staff && ["new", "accepted"].includes(item.state) && (
                <Button
                  disabled={action.busy || !question.trim()}
                  onClick={() => perform("clarify", { text: question })}
                >
                  Запросить уточнение
                </Button>
              )}
              {staff && (
                <Button
                  disabled={action.busy || !question.trim()}
                  onClick={() => perform("reject", { text: question })}
                >
                  Отклонить
                </Button>
              )}
              {client && (
                <Button
                  disabled={action.busy || !question.trim()}
                  onClick={() => perform("reply", { text: question })}
                >
                  Ответить
                </Button>
              )}
            </div>
          </>
        )}
        {staff && item.state === "accepted" && can(identity, "orders.read") && (
          <div className="actions">
            <Button onClick={() => setLinking(!linking)}>
              Связать с существующим заказом
            </Button>
            {can(identity, "orders.write", true) && (
              <Button onClick={() => navigate("orders/new")}>
                Сначала создать заказ
              </Button>
            )}
          </div>
        )}
        {linking && (
          <>
            <Notice>
              Заказ должен быть доступен вам и уже связан с тем же
              подтверждённым клиентом. Новый заказ создаётся отдельно.
            </Notice>
            <Select
              label="Доступный заказ"
              value={orderId}
              onChange={(e) => setOrderId(e.target.value)}
            >
              <option value="">Выберите заказ</option>
              {orders.result?.data.data.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.number} · {o.title}
                </option>
              ))}
            </Select>
            {orders.loading && <Loading />}
            <ErrorNotice error={orders.error} retry={orders.reload} />
            {orders.result && (
              <Pager
                page={orderPage}
                total={orders.result.data.totalItems}
                setPage={setOrderPage}
              />
            )}
            <Button
              disabled={!orderId || action.busy}
              onClick={() => perform("link", { orderId })}
            >
              Подтвердить связь
            </Button>
          </>
        )}
        <ErrorNotice error={action.error} />
      </Panel>
      <Panel className="stack">
        <h2>История обращения</h2>
        {history.loading && <Loading />}
        <ErrorNotice error={history.error} retry={history.reload} />
        {history.result && (
          <>
            {history.result.data.data.map((h) => (
              <article key={h.id} className="material-card">
                <p className="muted">
                  {dateLabel(h.createdAt)} ·{" "}
                  {h.actorKind === "client" ? "Клиент" : "Сотрудник"} ·{" "}
                  {labels[h.state]}
                </p>
                {h.text && <p className="comment-body">{h.text}</p>}
              </article>
            ))}
            <Pager
              page={historyPage}
              total={history.result.data.totalItems}
              setPage={setHistoryPage}
            />
          </>
        )}
      </Panel>
    </div>
  );
}
