import { useId, useState, type ComponentProps, type FormEvent } from "react";
import {
  Badge,
  Button,
  EmptyState,
  InputField as UIInputField,
  Loading,
  Notice,
  Panel,
  SelectField as UISelectField,
  TextAreaField as UITextAreaField,
} from "@da/ui";
import {
  ApiClient,
  can,
  isInternal,
  type ApprovalMode,
  type Identity,
  type Order,
  type OrderStage,
  type PageData,
  type Visibility,
  useAction,
  useRemote,
} from "./api";
import { ErrorNotice } from "./feedback";
import { dateLabel, hasNext } from "./format";

function InputField(props: Omit<ComponentProps<typeof UIInputField>, "id">) {
  return <UIInputField {...props} id={useId()} />;
}
function SelectField(props: Omit<ComponentProps<typeof UISelectField>, "id">) {
  return <UISelectField {...props} id={useId()} />;
}
function TextAreaField(
  props: Omit<ComponentProps<typeof UITextAreaField>, "id">,
) {
  return <UITextAreaField {...props} id={useId()} />;
}

export type MaterialOrder = Pick<
  Order,
  "id" | "archived" | "blocked" | "workflowId" | "partnerIds"
>;
export type TaskScope = { id: string; partnerId: string };
type PartnerOption = {
  id: string;
  partnerId?: string;
  title: string;
  state: string;
};
type Props = {
  api: ApiClient;
  identity: Identity;
  order: MaterialOrder;
  onChanged: () => void;
  taskScope?: TaskScope;
};
type Category = "initial" | "working" | "partner" | "final" | "other";
export type Doc = {
  id: string;
  fileId: string;
  versionId: string;
  stageId?: string | null;
  category: Category;
  group?: string | null;
  required: boolean;
  approvalMode: ApprovalMode;
  audiences?: Visibility[];
  partnerId?: string | null;
  partnerTaskId?: string | null;
  ownResult?: boolean;
  state: "pending" | "active" | "retired" | "cancelled";
  name: string | null;
  size: number | null;
  revision: number | bigint;
};
type Version = {
  id: string;
  fileId: string;
  name: string;
  number: number | bigint;
  size: number;
};
export type StorageFile = { id: string; currentVersion: Version };
type Decision = {
  id: string;
  role: "employee" | "client";
  decision: "approved" | "rejected";
  reason?: string | null;
  createdAt: string;
};
type Comment = {
  id: string;
  authorId: string;
  text: string;
  audience: Visibility;
  partnerId?: string | null;
  stageId?: string | null;
  attachmentLinkIds: string[];
  createdAt: string;
  updatedAt: string;
  revision: number | bigint;
};
const categories: Record<Category, string> = {
  initial: "Исходные",
  working: "Рабочие",
  partner: "Партнёрские",
  final: "Итоговые",
  other: "Прочие",
};
const modes: Record<ApprovalMode, string> = {
  none: "Без согласования",
  employee: "Сотрудник",
  client: "Клиент",
  both: "Сотрудник и клиент",
};
const audiences: Record<Visibility, string> = {
  internal: "Внутреннее",
  client: "Клиентское",
  partner: "Партнёрское",
};
const docState: Record<Doc["state"], string> = {
  pending: "Ожидает подтверждения",
  active: "Закреплён",
  retired: "Историческая версия",
  cancelled: "Отменён",
};
const tag = (item: { id: string; revision: number | bigint }) =>
  `"${item.id}:${item.revision}"`;
const base = (id: string) => `/api/v1/orders/${id}`;
export function Pager({
  page,
  total,
  setPage,
}: {
  page: number;
  total: number | bigint;
  setPage: (v: number) => void;
}) {
  return (
    <div className="row-between">
      <span className="muted">Страница {page}</span>
      <div className="actions">
        <Button disabled={page === 1} onClick={() => setPage(page - 1)}>
          Назад
        </Button>
        <Button
          disabled={!hasNext(page, 20, total)}
          onClick={() => setPage(page + 1)}
        >
          Далее
        </Button>
      </div>
    </div>
  );
}
export function StageChoice({
  api,
  order,
  value,
  onChange,
}: {
  api: ApiClient;
  order: MaterialOrder;
  value: string;
  onChange: (v: string, mode: ApprovalMode | null) => void;
}) {
  const stages = useRemote<PageData<OrderStage>>(
    api,
    order.workflowId ? base(order.id) + "/stages?page=1&pageSize=100" : null,
  );
  return (
    <>
      <SelectField
        label="Этап"
        value={value}
        onChange={(e) => {
          const s = stages.result?.data.data.find(
            (x) => x.id === e.target.value,
          );
          onChange(e.target.value, s?.approvalMode ?? null);
        }}
      >
        <option value="">Общий материал заказа</option>
        {stages.result?.data.data.map((s) => (
          <option key={s.id} value={s.id}>
            {s.name}
          </option>
        ))}
      </SelectField>
      <ErrorNotice error={stages.error} retry={stages.reload} />
    </>
  );
}
export function VersionChoice({
  api,
  fileId,
  value,
  onChange,
}: {
  api: ApiClient;
  fileId: string;
  value: string;
  onChange: (v: string) => void;
}) {
  const [page, setPage] = useState(1);
  const versions = useRemote<PageData<Version>>(
    api,
    fileId ? `/api/v1/files/${fileId}/versions?page=${page}&pageSize=20` : null,
  );
  return (
    <>
      <SelectField
        label="Версия файла"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        disabled={!fileId || versions.loading}
      >
        <option value="">Выберите версию</option>
        {versions.result?.data.data.map((v) => (
          <option key={v.id} value={v.id}>
            {v.name} · версия {String(v.number)}
          </option>
        ))}
      </SelectField>
      {versions.loading && <Loading />}
      <ErrorNotice error={versions.error} retry={versions.reload} />
      {versions.result && (
        <Pager
          page={page}
          total={versions.result.data.totalItems}
          setPage={setPage}
        />
      )}
    </>
  );
}
function DocumentForm({
  api,
  identity,
  order,
  onSaved,
  existing,
  onCancel,
  taskScope,
}: {
  api: ApiClient;
  identity: Identity;
  order: MaterialOrder;
  onSaved: () => void;
  existing?: Doc;
  onCancel: () => void;
  taskScope?: TaskScope;
}) {
  const [page, setPage] = useState(1);
  const files = useRemote<PageData<StorageFile>>(
    api,
    !existing && can(identity, "files.read")
      ? `/api/v1/files?orderId=${order.id}&page=${page}&pageSize=20`
      : null,
  );
  const [fileId, setFileId] = useState(existing?.fileId ?? "");
  const [versionId, setVersionId] = useState(existing?.versionId ?? "");
  const [stageId, setStageId] = useState(existing?.stageId ?? "");
  const [category, setCategory] = useState<Category>(
    existing?.category ?? "working",
  );
  const [group, setGroup] = useState(existing?.group ?? "");
  const [required, setRequired] = useState(existing?.required ?? false);
  const [client, setClient] = useState(
    existing?.audiences?.includes("client") ?? false,
  );
  const [taskId, setTaskId] = useState(
    taskScope?.id ?? existing?.partnerTaskId ?? "",
  );
  const taskOptions = useRemote<PageData<PartnerOption>>(
    api,
    !taskScope && can(identity, "orders.partner_tasks.read", true)
      ? base(order.id) + "/partner-tasks?page=1&pageSize=100"
      : null,
  );
  const partner =
    taskScope?.partnerId ??
    taskOptions.result?.data.data.find((t) => t.id === taskId)?.partnerId ??
    existing?.partnerId ??
    "";
  const [mode, setMode] = useState<ApprovalMode>(
    existing?.approvalMode ?? "none",
  );
  const [pending, setPending] = useState(false);
  const action = useAction();
  const submit = (e: FormEvent) => {
    e.preventDefault();
    void action.run(async () => {
      const common = {
        category,
        group: group.trim() || null,
        required,
        audiences: [
          "internal",
          ...(client ? ["client"] : []),
          ...(taskId ? ["partner"] : []),
        ],
        partnerId: taskId ? partner || null : null,
        partnerTaskId: taskId || null,
      };
      const response = existing
        ? await api.mutate<Doc>(
            "PATCH",
            base(order.id) + `/documents/${existing.id}`,
            common,
            tag(existing),
          )
        : await api.mutate<Doc>("POST", base(order.id) + "/documents", {
            ...common,
            fileId,
            versionId,
            stageId: stageId || null,
            approvalMode: mode,
          });
      setPending(response.data.state === "pending");
      onSaved();
      if (response.data.state !== "pending") onCancel();
    });
  };
  return (
    <form className="stack" onSubmit={submit}>
      <h3>
        {existing
          ? "Настроить связь"
          : "Закрепить существующую версию из хранилища"}
      </h3>
      {!existing && (
        <>
          <SelectField
            label="Файл из хранилища"
            value={fileId}
            disabled={!files.result}
            onChange={(e) => {
              setFileId(e.target.value);
              setVersionId("");
            }}
          >
            <option value="">Выберите файл</option>
            {files.result?.data.data.map((f) => (
              <option key={f.id} value={f.id}>
                {f.currentVersion.name}
              </option>
            ))}
          </SelectField>
          {files.loading && <Loading />}
          <ErrorNotice error={files.error} retry={files.reload} />
          {files.result && (
            <Pager
              page={page}
              total={files.result.data.totalItems}
              setPage={setPage}
            />
          )}
          {files.result?.data.data.length === 0 && (
            <Notice>В B пока нет доступных файлов заказа.</Notice>
          )}
          <VersionChoice
            key={fileId}
            api={api}
            fileId={fileId}
            value={versionId}
            onChange={setVersionId}
          />
          {!taskScope && (
            <StageChoice
              api={api}
              order={order}
              value={stageId}
              onChange={(id, approval) => {
                setStageId(id);
                setMode(approval ?? "none");
              }}
            />
          )}
        </>
      )}
      <SelectField
        label="Категория"
        value={category}
        onChange={(e) => setCategory(e.target.value as Category)}
      >
        {Object.entries(categories).map(([v, label]) => (
          <option key={v} value={v}>
            {label}
          </option>
        ))}
      </SelectField>
      <InputField
        label="Группа (необязательно)"
        value={group}
        maxLength={128}
        onChange={(e) => setGroup(e.target.value)}
      />
      <label className="visibility">
        <input
          type="checkbox"
          checked={required}
          onChange={(e) => setRequired(e.target.checked)}
        />{" "}
        Обязательный материал этапа
      </label>
      <fieldset className="visibility">
        <legend>Видимость</legend>
        <span className="muted">Сотрудники с правом доступа</span>
        <label>
          <input
            type="checkbox"
            checked={client}
            onChange={(e) => setClient(e.target.checked)}
          />{" "}
          Клиент
        </label>
        {taskScope ? (
          <p className="muted">
            Материал виден назначенному партнёру этой задачи.
          </p>
        ) : (
          <>
            <SelectField
              label="Назначенная партнёрская работа"
              value={taskId}
              onChange={(e) => setTaskId(e.target.value)}
            >
              <option value="">Не показывать партнёрам</option>
              {taskOptions.result?.data.data
                .filter((t) => t.state !== "withdrawn")
                .map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.title}
                  </option>
                ))}
            </SelectField>
            <ErrorNotice error={taskOptions.error} retry={taskOptions.reload} />
          </>
        )}
      </fieldset>
      {!existing && (
        <SelectField
          label="Режим согласования"
          value={mode}
          disabled={!!stageId}
          onChange={(e) => setMode(e.target.value as ApprovalMode)}
        >
          {Object.entries(modes).map(([v, label]) => (
            <option value={v} key={v}>
              {label}
            </option>
          ))}
        </SelectField>
      )}
      <ErrorNotice error={action.error} />
      {pending && (
        <Notice tone="warning">
          Связь записана, но B ещё не подтвердил версию. Проверьте её в списке
          материалов.
        </Notice>
      )}
      <div className="actions">
        <Button
          type="submit"
          disabled={
            action.busy || pending || (!existing && (!fileId || !versionId))
          }
        >
          {existing ? "Сохранить" : "Закрепить версию"}
        </Button>
        <Button onClick={onCancel} disabled={action.busy}>
          Закрыть
        </Button>
      </div>
    </form>
  );
}
function ApprovalPanel({
  api,
  identity,
  order,
  doc,
  onSaved,
}: {
  api: ApiClient;
  identity: Identity;
  order: MaterialOrder;
  doc: Doc;
  onSaved: () => void;
}) {
  const path = base(order.id) + `/documents/${doc.id}/approvals`;
  const decisions = useRemote<{ satisfied: boolean; data: Decision[] }>(
    api,
    path,
  );
  const [reason, setReason] = useState("");
  const action = useAction();
  const may =
    doc.state === "active" &&
    can(identity, "orders.documents.approve") &&
    ((isInternal(identity) &&
      ["employee", "both"].includes(doc.approvalMode)) ||
      (identity.user.kind === "client" &&
        ["client", "both"].includes(doc.approvalMode)));
  const decide = (decision: "approved" | "rejected") =>
    void action.run(async () => {
      await api.mutate<Doc>(
        "POST",
        path,
        { versionId: doc.versionId, decision, reason: reason.trim() || null },
        tag(doc),
      );
      setReason("");
      decisions.reload();
      onSaved();
    });
  return (
    <div className="stack compact">
      {decisions.loading && <Loading />}
      <ErrorNotice error={decisions.error} retry={decisions.reload} />
      {decisions.result && (
        <>
          <p>
            {decisions.result.data.satisfied
              ? "Согласование выполнено"
              : "Согласование ожидается"}
          </p>
          {decisions.result.data.data.map((d) => (
            <div key={d.id} className="row-between">
              <p>
                {d.role === "employee" ? "Сотрудник" : "Клиент"} ·{" "}
                {dateLabel(d.createdAt)}{" "}
                {d.reason && <span> · {d.reason}</span>}
              </p>
              <Badge tone={d.decision === "approved" ? "success" : "warning"}>
                {d.decision === "approved" ? "Одобрено" : "На доработку"}
              </Badge>
            </div>
          ))}
        </>
      )}
      {may && (
        <>
          <TextAreaField
            label="Комментарий к решению"
            value={reason}
            maxLength={4000}
            onChange={(e) => setReason(e.target.value)}
          />
          <ErrorNotice error={action.error} />
          <div className="actions">
            <Button disabled={action.busy} onClick={() => decide("approved")}>
              Одобрить версию
            </Button>
            <Button disabled={action.busy} onClick={() => decide("rejected")}>
              Вернуть на доработку
            </Button>
          </div>
        </>
      )}
    </div>
  );
}
function DocumentCard({
  api,
  identity,
  order,
  doc,
  onSaved,
  taskScope,
}: {
  api: ApiClient;
  identity: Identity;
  order: MaterialOrder;
  doc: Doc;
  onSaved: () => void;
  taskScope?: TaskScope;
}) {
  const [mode, setMode] = useState<
    "approval" | "replace" | "edit" | "retire" | null
  >(null);
  const [version, setVersion] = useState("");
  const action = useAction();
  const manager =
    can(identity, "orders.documents.manage", true) &&
    !order.archived &&
    !order.blocked;
  const path = base(order.id) + `/documents/${doc.id}`;
  function run(kind: "reconcile" | "retire" | "replace") {
    void action.run(async () => {
      if (kind === "retire")
        await api.mutate("DELETE", path, undefined, tag(doc));
      else if (kind === "replace")
        await api.mutate<Doc>(
          "POST",
          path + "/versions",
          { versionId: version },
          tag(doc),
        );
      else
        await api.mutate<Doc>(
          "POST",
          identity.user.kind === "partner" && taskScope
            ? base(order.id) +
                `/partner-tasks/${taskScope.id}/results/${doc.id}/reconcile`
            : path + "/reconcile",
        );
      setMode(null);
      onSaved();
    });
  }
  return (
    <article className="material-card stack">
      <div className="row-between">
        <div>
          <h3>{doc.name ?? "Версия ожидает B"}</h3>
          <span className="muted">
            {categories[doc.category]} {doc.group && ` · ${doc.group}`} ·{" "}
            {modes[doc.approvalMode]}
          </span>
        </div>
        <Badge
          tone={
            doc.state === "active"
              ? "success"
              : doc.state === "pending"
                ? "warning"
                : "neutral"
          }
        >
          {docState[doc.state]}
        </Badge>
      </div>
      {doc.required && <p className="da-hint">Обязательный материал</p>}
      {doc.size && (
        <p className="da-hint">
          Размер: {new Intl.NumberFormat("ru-RU").format(doc.size)} байт
        </p>
      )}
      <ErrorNotice error={action.error} />
      <div className="actions">
        {doc.state === "active" && (
          <Button
            onClick={() => setMode(mode === "approval" ? null : "approval")}
          >
            Согласование
          </Button>
        )}
        {(manager ||
          (identity.user.kind === "partner" &&
            taskScope &&
            doc.ownResult &&
            can(identity, "orders.partner_tasks.execute"))) &&
          doc.state === "pending" && (
            <Button disabled={action.busy} onClick={() => run("reconcile")}>
              Сверить закрепление
            </Button>
          )}
        {manager && doc.state === "active" && (
          <>
            <Button onClick={() => setMode("edit")}>Настроить</Button>
            <Button onClick={() => setMode("replace")}>Новая версия</Button>
            <Button onClick={() => setMode("retire")}>Снять связь</Button>
          </>
        )}
      </div>
      {mode === "approval" && (
        <ApprovalPanel
          api={api}
          identity={identity}
          order={order}
          doc={doc}
          onSaved={onSaved}
        />
      )}
      {mode === "edit" && (
        <DocumentForm
          api={api}
          identity={identity}
          order={order}
          existing={doc}
          taskScope={taskScope}
          onSaved={onSaved}
          onCancel={() => setMode(null)}
        />
      )}
      {mode === "replace" && (
        <>
          <VersionChoice
            api={api}
            fileId={doc.fileId}
            value={version}
            onChange={setVersion}
          />
          <Notice>
            Новая версия не наследует старые решения. Предыдущая остаётся в
            истории.
          </Notice>
          <div className="actions">
            <Button
              disabled={action.busy || !version || version === doc.versionId}
              onClick={() => run("replace")}
            >
              Закрепить новую
            </Button>
            <Button onClick={() => setMode(null)}>Отмена</Button>
          </div>
        </>
      )}
      {mode === "retire" && (
        <>
          <Notice tone="warning">
            Связь будет снята, но файл и история останутся.
          </Notice>
          <div className="actions">
            <Button disabled={action.busy} onClick={() => run("retire")}>
              Подтвердить
            </Button>
            <Button onClick={() => setMode(null)}>Отмена</Button>
          </div>
        </>
      )}
    </article>
  );
}
export function MaterialsPanel({
  api,
  identity,
  order,
  onChanged,
  taskScope,
}: Props) {
  const [page, setPage] = useState(1);
  const [adding, setAdding] = useState(false);
  const remote = useRemote<PageData<Doc>>(
    api,
    base(order.id) +
      `/documents?page=${page}&pageSize=20${taskScope ? "&partnerTaskId=" + taskScope.id : ""}`,
  );
  const saved = () => {
    remote.reload();
    onChanged();
  };
  const canAdd =
    can(identity, "orders.documents.manage", true) &&
    can(identity, "files.read") &&
    !order.archived &&
    !order.blocked;
  return (
    <Panel className="stack">
      <div className="row-between">
        <h2>Материалы</h2>
        {canAdd && (
          <Button onClick={() => setAdding(!adding)}>
            {adding ? "Закрыть" : "Закрепить файл"}
          </Button>
        )}
      </div>
      {adding && (
        <DocumentForm
          api={api}
          identity={identity}
          order={order}
          taskScope={taskScope}
          onSaved={saved}
          onCancel={() => setAdding(false)}
        />
      )}
      {remote.loading && <Loading />}
      <ErrorNotice error={remote.error} retry={remote.reload} />
      {remote.result && (
        <>
          {remote.result.data.data.length === 0 && (
            <EmptyState title="Нет материалов">
              Здесь появятся закреплённые версии файлов.
            </EmptyState>
          )}
          {remote.result.data.data.map((doc) => (
            <DocumentCard
              key={doc.id}
              api={api}
              identity={identity}
              order={order}
              doc={doc}
              taskScope={taskScope}
              onSaved={saved}
            />
          ))}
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
function CommentCard({
  api,
  identity,
  order,
  comment,
  onSaved,
  files,
}: {
  api: ApiClient;
  identity: Identity;
  order: MaterialOrder;
  comment: Comment;
  onSaved: () => void;
  files: Doc[];
}) {
  const [mode, setMode] = useState<"edit" | "delete" | "history" | null>(null);
  const [text, setText] = useState(comment.text);
  const history = useRemote<
    PageData<{
      id: string;
      action: string;
      createdAt: string;
      before?: Comment | null;
      after: Comment;
    }>
  >(
    api,
    mode === "history"
      ? base(order.id) + `/comments/${comment.id}/history?page=1&pageSize=20`
      : null,
  );
  const own = comment.authorId === identity.user.id;
  const modifier = own || can(identity, "comments.manage", true);
  const editable =
    modifier &&
    can(identity, "comments.write") &&
    !order.archived &&
    !order.blocked;
  const action = useAction();
  function save(remove = false) {
    void action.run(async () => {
      await api.mutate(
        remove ? "DELETE" : "PATCH",
        base(order.id) + `/comments/${comment.id}`,
        remove ? undefined : { text },
        tag(comment),
      );
      setMode(null);
      onSaved();
    });
  }
  return (
    <article className="material-card stack">
      <div className="row-between">
        <Badge>{audiences[comment.audience]}</Badge>
        <span className="muted">
          {dateLabel(comment.createdAt)}
          {comment.revision > 1 ? " · изменено" : ""}
        </span>
      </div>
      <p className="comment-body">{comment.text}</p>
      {comment.attachmentLinkIds.map((id) => (
        <span key={id} className="da-hint">
          {files.find((f) => f.id === id)?.name ?? "Разрешённое вложение"}
        </span>
      ))}
      <div className="actions">
        {editable && (
          <>
            <Button
              onClick={() => {
                setText(comment.text);
                setMode("edit");
              }}
            >
              Редактировать
            </Button>
            <Button onClick={() => setMode("delete")}>Удалить</Button>
          </>
        )}
        {modifier && (
          <Button
            onClick={() => setMode(mode === "history" ? null : "history")}
          >
            История
          </Button>
        )}
      </div>
      <ErrorNotice error={action.error} />
      {mode === "edit" && (
        <>
          <TextAreaField
            label="Сообщение"
            value={text}
            onChange={(e) => setText(e.target.value)}
            maxLength={10000}
          />
          <div className="actions">
            <Button
              disabled={action.busy || !text.trim()}
              onClick={() => save()}
            >
              Сохранить
            </Button>
            <Button onClick={() => setMode(null)}>Отмена</Button>
          </div>
        </>
      )}
      {mode === "delete" && (
        <>
          <Notice tone="warning">
            Сообщение скроется, история сохранится.
          </Notice>
          <div className="actions">
            <Button disabled={action.busy} onClick={() => save(true)}>
              Удалить
            </Button>
            <Button onClick={() => setMode(null)}>Отмена</Button>
          </div>
        </>
      )}
      {mode === "history" && (
        <>
          {history.loading && <Loading />}
          <ErrorNotice error={history.error} retry={history.reload} />
          {history.result?.data.data.map((h) => (
            <div key={h.id}>
              <p className="muted">{dateLabel(h.createdAt)}</p>
              <p className="comment-body">{h.after.text}</p>
            </div>
          ))}
        </>
      )}
    </article>
  );
}
export function DiscussionPanel({
  api,
  identity,
  order,
  onChanged,
  taskScope,
}: Props) {
  const [page, setPage] = useState(1);
  const remote = useRemote<PageData<Comment>>(
    api,
    base(order.id) +
      `/comments?page=${page}&pageSize=20${taskScope ? "&partnerTaskId=" + taskScope.id : ""}`,
  );
  const materials = useRemote<PageData<Doc>>(
    api,
    can(identity, "orders.documents.read")
      ? base(order.id) +
          `/documents?page=1&pageSize=100${taskScope ? "&partnerTaskId=" + taskScope.id : ""}`
      : null,
  );
  const files =
    materials.result?.data.data.filter((d) => d.state === "active") ?? [];
  const internal = isInternal(identity);
  const [audience, setAudience] = useState<Visibility>(
    taskScope
      ? "partner"
      : internal
        ? "internal"
        : identity.user.kind === "partner"
          ? "partner"
          : "client",
  );
  const [taskId, setTaskId] = useState(taskScope?.id ?? "");
  const taskOptions = useRemote<PageData<PartnerOption>>(
    api,
    !taskScope && internal && can(identity, "orders.partner_tasks.read", true)
      ? base(order.id) + "/partner-tasks?page=1&pageSize=100"
      : null,
  );
  const partner =
    taskScope?.partnerId ??
    taskOptions.result?.data.data.find((t) => t.id === taskId)?.partnerId ??
    "";
  const [stage, setStage] = useState("");
  const [text, setText] = useState("");
  const [attachments, setAttachments] = useState<string[]>([]);
  const action = useAction();
  const eligible = files.filter(
    (d) =>
      !internal ||
      (d.audiences?.includes(audience) &&
        (audience !== "partner" || d.partnerTaskId === taskId)),
  );
  const saved = () => {
    remote.reload();
    onChanged();
  };
  function send(e: FormEvent) {
    e.preventDefault();
    void action.run(async () => {
      await api.mutate<Comment>("POST", base(order.id) + "/comments", {
        text,
        visibility: audience === "internal" ? "internal" : "external",
        audience,
        partnerId:
          audience === "partner"
            ? internal
              ? partner
              : identity.user.id
            : null,
        stageId: stage || null,
        partnerTaskId: audience === "partner" ? taskId || null : null,
        attachmentLinkIds: attachments,
      });
      setText("");
      setAttachments([]);
      saved();
    });
  }
  return (
    <Panel className="stack">
      <h2>Обсуждения</h2>
      {can(identity, "comments.write") && !order.archived && !order.blocked && (
        <form className="stack" onSubmit={send}>
          {internal && !taskScope && (
            <>
              <SelectField
                label="Область обсуждения"
                value={audience}
                onChange={(e) => {
                  setAudience(e.target.value as Visibility);
                  setStage("");
                  setAttachments([]);
                }}
              >
                {Object.entries(audiences).map(([v, label]) => (
                  <option value={v} key={v}>
                    {label}
                  </option>
                ))}
              </SelectField>
              {audience === "partner" && (
                <SelectField
                  label="Назначенная партнёрская работа"
                  value={taskId}
                  onChange={(e) => {
                    setTaskId(e.target.value);
                    setAttachments([]);
                  }}
                >
                  <option value="">Выберите работу</option>
                  {taskOptions.result?.data.data
                    .filter((t) => t.state !== "withdrawn")
                    .map((t) => (
                      <option value={t.id} key={t.id}>
                        {t.title}
                      </option>
                    ))}
                </SelectField>
              )}
              {audience !== "partner" && (
                <StageChoice
                  api={api}
                  order={order}
                  value={stage}
                  onChange={setStage}
                />
              )}
            </>
          )}
          <TextAreaField
            label="Сообщение"
            value={text}
            maxLength={10000}
            onChange={(e) => setText(e.target.value)}
          />
          {eligible.length > 0 && (
            <fieldset className="visibility">
              <legend>Закреплённые вложения</legend>
              {eligible.map((d) => (
                <label key={d.id}>
                  <input
                    type="checkbox"
                    checked={attachments.includes(d.id)}
                    onChange={(e) =>
                      setAttachments((old) =>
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
          <ErrorNotice error={action.error} />
          <Button
            type="submit"
            disabled={
              action.busy ||
              !text.trim() ||
              (internal && audience === "partner" && !partner)
            }
          >
            Отправить
          </Button>
        </form>
      )}
      {remote.loading && <Loading />}
      <ErrorNotice error={remote.error} retry={remote.reload} />
      {remote.result && (
        <>
          {remote.result.data.data.length === 0 && (
            <EmptyState title="Нет сообщений">
              Доступные обсуждения появятся здесь.
            </EmptyState>
          )}
          {remote.result.data.data.map((c) => (
            <CommentCard
              key={c.id}
              api={api}
              identity={identity}
              order={order}
              comment={c}
              files={files}
              onSaved={saved}
            />
          ))}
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
