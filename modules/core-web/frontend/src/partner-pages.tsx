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
import { dateLabel, fromDateTimeInput, toDateTimeInput } from "./format";
import {
  DiscussionPanel,
  MaterialsPanel,
  Pager,
  StageChoice,
  VersionChoice,
  type Doc,
  type MaterialOrder,
  type StorageFile,
  type TaskScope,
} from "./material-panels";
import { Input, Select, Text, type Navigate } from "./workspace-fields";

type TaskState =
  | "assigned"
  | "accepted"
  | "declined"
  | "submitted"
  | "rework"
  | "completed"
  | "withdrawn";
type Task = {
  id: string;
  orderId: string;
  partnerId?: string;
  stageId?: string | null;
  title: string;
  instructions: string;
  requiresMaterial: boolean;
  state: TaskState;
  revision: number | bigint;
  deadline: string | null;
  deadlineDate: string | null;
  createdAt: string;
  updatedAt: string;
};
type Common = { api: ApiClient; identity: Identity; navigate: Navigate };
const labels: Record<TaskState, string> = {
  assigned: "Назначено",
  accepted: "Принято",
  declined: "Отказ",
  submitted: "Сдано",
  rework: "Доработка",
  completed: "Завершено",
  withdrawn: "Отозвано",
};
const tag = (item: { id: string; revision: number | bigint }) =>
  `"${item.id}:${item.revision}"`;
const taskUrl = (orderId: string, taskId: string) =>
  `/api/v1/orders/${orderId}/partner-tasks/${taskId}`;
const taskRoute = (task: Task) => `tasks/${task.orderId}/${task.id}`;

function DeadlineEditor({
  initial,
  onChange,
}: {
  initial?: Task;
  onChange: (value: {
    deadline: string | null;
    deadlineDate: string | null;
  }) => void;
}) {
  const [mode, setMode] = useState<"none" | "date" | "time">(
    initial?.deadlineDate ? "date" : initial?.deadline ? "time" : "none",
  );
  const [date, setDate] = useState(initial?.deadlineDate ?? "");
  const [time, setTime] = useState(toDateTimeInput(initial?.deadline ?? null));
  const emit = (m: typeof mode, d: string, t: string) =>
    onChange({
      deadline: m === "time" ? fromDateTimeInput(t) : null,
      deadlineDate: m === "date" && d ? d : null,
    });
  return (
    <div className="stack compact">
      <Select
        label="Срок"
        value={mode}
        onChange={(e) => {
          const m = e.target.value as typeof mode;
          setMode(m);
          emit(m, date, time);
        }}
      >
        <option value="none">Не задан</option>
        <option value="date">Календарная дата</option>
        <option value="time">Дата и время (МСК)</option>
      </Select>
      {mode === "date" && (
        <Input
          label="Календарная дата"
          type="date"
          value={date}
          onChange={(e) => {
            setDate(e.target.value);
            emit(mode, e.target.value, time);
          }}
        />
      )}
      {mode === "time" && (
        <Input
          label="Дата и время (МСК)"
          type="datetime-local"
          value={time}
          onChange={(e) => {
            setTime(e.target.value);
            emit(mode, date, e.target.value);
          }}
        />
      )}
    </div>
  );
}
function TaskForm({
  api,
  order,
  task,
  onSaved,
  onCancel,
}: {
  api: ApiClient;
  order: MaterialOrder;
  task?: Task;
  onSaved: () => void;
  onCancel: () => void;
}) {
  const [partner, setPartner] = useState(task?.partnerId ?? "");
  const [stage, setStage] = useState(task?.stageId ?? "");
  const [title, setTitle] = useState(task?.title ?? "");
  const [instructions, setInstructions] = useState(task?.instructions ?? "");
  const [required, setRequired] = useState(task?.requiresMaterial ?? true);
  const [deadline, setDeadline] = useState({
    deadline: task?.deadline ?? null,
    deadlineDate: task?.deadlineDate ?? null,
  });
  const action = useAction();
  const editable = !task || ["assigned", "rework"].includes(task.state);
  function save(e: FormEvent) {
    e.preventDefault();
    void action.run(async () => {
      const fields = {
        ...(editable
          ? { title, instructions, requiresMaterial: required }
          : {}),
        ...deadline,
      };
      if (task)
        await api.mutate(
          "PATCH",
          taskUrl(order.id, task.id),
          fields,
          tag(task),
        );
      else
        await api.mutate("POST", `/api/v1/orders/${order.id}/partner-tasks`, {
          ...fields,
          partnerId: partner,
          stageId: stage || null,
        });
      onSaved();
      onCancel();
    });
  }
  return (
    <form className="stack" onSubmit={save}>
      <h3>{task ? "Настройки задания" : "Назначить партнёрскую работу"}</h3>
      {!task && (
        <>
          <Select
            label="Партнёр заказа"
            value={partner}
            onChange={(e) => setPartner(e.target.value)}
            required
          >
            <option value="">Выберите партнёра</option>
            {order.partnerIds?.map((p, i) => (
              <option value={p} key={p}>
                Партнёр {i + 1} ({p})
              </option>
            ))}
          </Select>
          <StageChoice
            api={api}
            order={order}
            value={stage}
            onChange={setStage}
          />
        </>
      )}
      <Input
        label="Название работы для партнёра"
        value={title}
        maxLength={256}
        disabled={!editable}
        onChange={(e) => setTitle(e.target.value)}
        required
      />
      <Text
        label="Указания партнёру"
        value={instructions}
        maxLength={10000}
        disabled={!editable}
        onChange={(e) => setInstructions(e.target.value)}
      />
      <label className="visibility">
        <input
          type="checkbox"
          checked={required}
          disabled={!editable}
          onChange={(e) => setRequired(e.target.checked)}
        />{" "}
        Требуется подтверждённая версия файла
      </label>
      <DeadlineEditor initial={task} onChange={setDeadline} />
      <ErrorNotice error={action.error} />
      <div className="actions">
        <Button
          type="submit"
          disabled={action.busy || !title.trim() || (!task && !partner)}
        >
          {task ? "Сохранить" : "Назначить"}
        </Button>
        <Button onClick={onCancel}>Отмена</Button>
      </div>
    </form>
  );
}
function TaskRows({ tasks, navigate }: { tasks: Task[]; navigate: Navigate }) {
  return tasks.length ? (
    <div className="stack">
      {tasks.map((t) => (
        <article className="material-card" key={t.id}>
          <div className="row-between">
            <h3>{t.title}</h3>
            <Badge
              tone={
                t.state === "completed"
                  ? "success"
                  : t.state === "rework"
                    ? "warning"
                    : "neutral"
              }
            >
              {labels[t.state]}
            </Badge>
          </div>
          <p className="muted">
            Срок: {dateLabel(t.deadlineDate ?? t.deadline)} ·{" "}
            {t.requiresMaterial
              ? "Требуется материал"
              : "Возможен текстовый результат"}
          </p>
          <Button onClick={() => navigate(taskRoute(t))}>Открыть работу</Button>
        </article>
      ))}
    </div>
  ) : (
    <EmptyState title="Нет доступных работ">
      Здесь появятся назначенные задачи.
    </EmptyState>
  );
}
export function OrderPartnerTasks({
  api,
  identity,
  order,
  navigate,
}: {
  api: ApiClient;
  identity: Identity;
  order: Order;
  navigate: Navigate;
}) {
  const [page, setPage] = useState(1);
  const [adding, setAdding] = useState(false);
  const remote = useRemote<PageData<Task>>(
    api,
    `/api/v1/orders/${order.id}/partner-tasks?page=${page}&pageSize=20`,
  );
  return (
    <Panel className="stack">
      <div className="row-between">
        <h2>Партнёрские работы</h2>
        {can(identity, "orders.partner_tasks.manage", true) &&
          !order.archived &&
          !order.blocked && (
            <Button onClick={() => setAdding(!adding)}>
              {adding ? "Закрыть" : "Назначить"}
            </Button>
          )}
      </div>
      {adding && (
        <TaskForm
          api={api}
          order={order}
          onSaved={remote.reload}
          onCancel={() => setAdding(false)}
        />
      )}
      {remote.loading && <Loading />}
      <ErrorNotice error={remote.error} retry={remote.reload} />
      {remote.result && (
        <>
          <TaskRows tasks={remote.result.data.data} navigate={navigate} />
          <Pager
            page={page}
            total={remote.result.data.totalItems}
            setPage={setPage}
          />
        </>
      )}
    </Panel>
  );
}
export function TasksPage({ api, navigate }: Common) {
  const [page, setPage] = useState(1);
  const [state, setState] = useState("");
  const remote = useRemote<PageData<Task>>(
    api,
    `/api/v1/partner-tasks?page=${page}&pageSize=20${state ? "&state=" + state : ""}`,
  );
  return (
    <div className="stack">
      <h1>Партнёрские задания</h1>
      <Panel className="stack">
        <Select
          label="Состояние работы"
          value={state}
          onChange={(e) => {
            setState(e.target.value);
            setPage(1);
          }}
        >
          <option value="">Все доступные</option>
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
            <TaskRows tasks={remote.result.data.data} navigate={navigate} />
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

function PinResult({
  api,
  task,
  onSaved,
}: {
  api: ApiClient;
  task: Task;
  onSaved: () => void;
}) {
  const [page, setPage] = useState(1);
  const files = useRemote<PageData<StorageFile>>(
    api,
    `/api/v1/files?orderId=${task.orderId}&page=${page}&pageSize=20`,
  );
  const [file, setFile] = useState("");
  const [version, setVersion] = useState("");
  const [pending, setPending] = useState(false);
  const action = useAction();
  function submit(e: FormEvent) {
    e.preventDefault();
    void action.run(async () => {
      const result = await api.mutate<Doc>(
        "POST",
        taskUrl(task.orderId, task.id) + "/results",
        { fileId: file, versionId: version },
      );
      setPending(result.data.state === "pending");
      setFile("");
      setVersion("");
      onSaved();
    });
  }
  return (
    <form className="stack" onSubmit={submit}>
      <h3>Закрепить результат из B</h3>
      <p className="muted">
        Выберите готовую версию из разрешённого хранилища. Передача файла
        остаётся в модуле B.
      </p>
      <Select
        label="Файл результата"
        value={file}
        onChange={(e) => {
          setFile(e.target.value);
          setVersion("");
        }}
        disabled={!files.result}
      >
        <option value="">Выберите файл</option>
        {files.result?.data.data.map((f) => (
          <option key={f.id} value={f.id}>
            {f.currentVersion.name}
          </option>
        ))}
      </Select>
      {files.loading && <Loading />}
      <ErrorNotice error={files.error} retry={files.reload} />
      {files.result && (
        <Pager
          page={page}
          total={files.result.data.totalItems}
          setPage={setPage}
        />
      )}
      <VersionChoice
        key={file}
        api={api}
        fileId={file}
        value={version}
        onChange={setVersion}
      />
      {pending && (
        <Notice tone="warning">
          Закрепление ожидает подтверждения B. Сверьте его в списке материалов.
        </Notice>
      )}
      <ErrorNotice error={action.error} />
      <Button type="submit" disabled={!file || !version || action.busy}>
        Закрепить версию
      </Button>
    </form>
  );
}
type TaskHistory = {
  id: string;
  revision: number | bigint;
  action: string;
  state: TaskState;
  reason?: string | null;
  resultText?: string | null;
  results?: { linkId: string; versionId: string }[];
  createdAt: string;
};
export function TaskDetail({
  api,
  identity,
  navigate,
  orderId,
  taskId,
}: Common & { orderId: string; taskId: string }) {
  const url = taskUrl(orderId, taskId);
  const remote = useRemote<Task>(api, url);
  const [editing, setEditing] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [historyPage, setHistoryPage] = useState(1);
  const [reason, setReason] = useState("");
  const [text, setText] = useState("");
  const [links, setLinks] = useState<string[]>([]);
  const [refresh, setRefresh] = useState(0);
  const action = useAction();
  const history = useRemote<PageData<TaskHistory>>(
    api,
    historyOpen ? url + `/history?page=${historyPage}&pageSize=20` : null,
  );
  const docs = useRemote<PageData<Doc>>(
    api,
    can(identity, "orders.documents.read")
      ? `/api/v1/orders/${orderId}/documents?partnerTaskId=${taskId}&page=1&pageSize=100`
      : null,
  );
  const task = remote.result?.data;
  const changed = () => {
    remote.reload();
    docs.reload();
    history.reload();
    setRefresh((r) => r + 1);
  };
  if (!task)
    return remote.loading ? (
      <Loading />
    ) : (
      <ErrorNotice error={remote.error} retry={remote.reload} />
    );
  const staff =
    isInternal(identity) && can(identity, "orders.partner_tasks.manage", true);
  const partner =
    identity.user.kind === "partner" &&
    can(identity, "orders.partner_tasks.execute");
  const terminal = ["completed", "withdrawn", "declined"].includes(task.state);
  const context: MaterialOrder = { id: orderId, blocked: terminal };
  const taskScope: TaskScope = {
    id: taskId,
    partnerId: task.partnerId ?? identity.user.id,
  };
  const files =
    docs.result?.data.data.filter((d) => d.state === "active" && d.ownResult) ??
    [];
  function command(name: string, extra: Record<string, unknown> = {}) {
    void action.run(async () => {
      await api.mutate(
        "POST",
        url + "/actions",
        { action: name, ...extra },
        tag(task!),
      );
      setReason("");
      setText("");
      setLinks([]);
      changed();
    });
  }
  return (
    <div className="stack">
      <Button onClick={() => navigate("tasks")}>К списку заданий</Button>
      <header className="page-heading">
        <div>
          <p className="eyebrow">Партнёрская работа</p>
          <h1>{task.title}</h1>
          <Badge>{labels[task.state]}</Badge>
        </div>
        {staff && !terminal && (
          <Button onClick={() => setEditing((v) => !v)}>Настроить</Button>
        )}
      </header>
      <Panel className="stack">
        <h2>Указания и сроки</h2>
        <p className="comment-body">
          {task.instructions || "Дополнительных указаний нет."}
        </p>
        <p>
          Срок: {dateLabel(task.deadlineDate ?? task.deadline)} ·{" "}
          {task.requiresMaterial
            ? "Файл обязателен"
            : "Можно сдать текстовый результат"}
        </p>
        {editing && (
          <TaskForm
            api={api}
            order={context}
            task={task}
            onSaved={changed}
            onCancel={() => setEditing(false)}
          />
        )}
        {partner && ["assigned", "rework"].includes(task.state) && (
          <Button disabled={action.busy} onClick={() => command("accept")}>
            Принять работу
          </Button>
        )}
        {((partner &&
          ["assigned", "accepted", "rework"].includes(task.state)) ||
          (staff && task.state !== "withdrawn")) && (
          <>
            <Text
              label="Причина отказа, отзыва или доработки"
              value={reason}
              maxLength={4000}
              onChange={(e) => setReason(e.target.value)}
            />
            <div className="actions">
              {partner &&
                ["assigned", "accepted", "rework"].includes(task.state) && (
                  <Button
                    disabled={action.busy || !reason.trim()}
                    onClick={() => command("decline", { reason })}
                  >
                    Отказаться
                  </Button>
                )}
              {staff && task.state === "submitted" && (
                <>
                  <Button
                    disabled={action.busy}
                    onClick={() => command("review.complete")}
                  >
                    Принять результат
                  </Button>
                  <Button
                    disabled={action.busy || !reason.trim()}
                    onClick={() => command("review.rework", { reason })}
                  >
                    На доработку
                  </Button>
                </>
              )}
              {staff && task.state !== "withdrawn" && (
                <Button
                  disabled={action.busy || !reason.trim()}
                  onClick={() => command("withdraw", { reason })}
                >
                  Отозвать доступ
                </Button>
              )}
            </div>
          </>
        )}
        <ErrorNotice error={action.error} />
      </Panel>
      {partner && task.state === "accepted" && (
        <Panel className="stack">
          <h2>Сдать работу</h2>
          {can(identity, "files.read") &&
            can(identity, "orders.documents.read") && (
              <PinResult
                api={api}
                task={task}
                onSaved={() => {
                  docs.reload();
                  setRefresh((r) => r + 1);
                }}
              />
            )}
          <Text
            label="Текст результата"
            value={text}
            maxLength={10000}
            onChange={(e) => setText(e.target.value)}
          />
          {files.length > 0 && (
            <fieldset className="visibility">
              <legend>Подтверждённые версии результата</legend>
              {files.map((d) => (
                <label key={d.id}>
                  <input
                    type="checkbox"
                    checked={links.includes(d.id)}
                    onChange={(e) =>
                      setLinks((old) =>
                        e.target.checked
                          ? [...old, d.id]
                          : old.filter((x) => x !== d.id),
                      )
                    }
                  />
                  {d.name ?? "Файл"}
                </label>
              ))}
            </fieldset>
          )}
          <ErrorNotice error={docs.error} retry={docs.reload} />
          <Button
            disabled={
              action.busy ||
              (task.requiresMaterial
                ? !links.length
                : !links.length && !text.trim())
            }
            onClick={() =>
              command("submit", {
                resultLinkIds: links,
                resultText: text.trim() || null,
              })
            }
          >
            Отправить результат
          </Button>
        </Panel>
      )}
      {can(identity, "orders.documents.read") && (
        <MaterialsPanel
          key={"materials" + refresh}
          api={api}
          identity={identity}
          order={context}
          taskScope={taskScope}
          onChanged={() => docs.reload()}
        />
      )}
      {can(identity, "comments.read") && (
        <DiscussionPanel
          api={api}
          identity={identity}
          order={context}
          taskScope={taskScope}
          onChanged={() => undefined}
        />
      )}
      <Panel className="stack">
        <div className="row-between">
          <h2>История работы</h2>
          <Button onClick={() => setHistoryOpen((v) => !v)}>
            {historyOpen ? "Скрыть" : "Показать"}
          </Button>
        </div>
        {history.loading && <Loading />}
        <ErrorNotice error={history.error} retry={history.reload} />
        {history.result && (
          <>
            {history.result.data.data.map((h) => (
              <article key={h.id} className="material-card">
                <p>
                  {labels[h.state]} · {dateLabel(h.createdAt)}
                </p>
                {h.reason && <p className="comment-body">{h.reason}</p>}
                {h.resultText && <p className="comment-body">{h.resultText}</p>}
                {h.results?.length ? (
                  <p className="muted">Версий результата: {h.results.length}</p>
                ) : null}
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
