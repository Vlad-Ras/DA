import { useState } from "react";
import {
  Badge,
  Button,
  Dialog,
  EmptyState,
  InputField,
  Loading,
  Notice,
  Panel,
  SelectField,
  TextAreaField,
} from "@da/ui";
import {
  ApiClient,
  ApiError,
  can,
  type Identity,
  type Order,
  type OrderStage,
  type PageData,
  type Workflow,
  type WorkflowVersion,
  useAction,
  useRemote,
} from "./api";
import { ErrorNotice } from "./feedback";
import {
  deadlineLabel,
  fromDateTimeInput,
  hasNext,
  stageNames,
  stageTone,
  toDateTimeInput,
} from "./format";
import { DeadlineFields, type DeadlineMode } from "./order-editor";
import {
  StageEditor,
  StageSelect,
  stageDrafts,
  stagePayload,
  type StageDraft,
} from "./stage-editor";

type Command = {
  action: string;
  label: string;
  stage?: OrderStage;
  reason?: boolean;
  disabled?: boolean;
  kind: "order" | "stage" | "assignment" | "assign" | "deadline" | "correction";
};
function VersionPicker({
  api,
  order,
  etag,
  onChanged,
}: {
  api: ApiClient;
  order: Order;
  etag: string;
  onChanged: () => void;
}) {
  const [workflow, setWorkflow] = useState("");
  const [version, setVersion] = useState("");
  const [versionPage, setVersionPage] = useState(1);
  const [page, setPage] = useState(1);
  const versions = useRemote<PageData<WorkflowVersion>>(
    api,
    workflow
      ? `/api/v1/workflows/${workflow}/versions?page=${versionPage}&pageSize=100`
      : null,
  );
  const templates = useRemote<PageData<Workflow>>(
    api,
    `/api/v1/workflows?page=${page}&pageSize=100`,
  );
  const action = useAction();
  return (
    <form
      className="stack"
      onSubmit={(e) => {
        e.preventDefault();
        void action.run(async () => {
          await api.mutate(
            "PUT",
            `/api/v1/orders/${order.id}/workflow`,
            { workflowId: workflow, versionId: version },
            etag,
          );
          onChanged();
        });
      }}
    >
      <h3>Назначить опубликованный процесс</h3>
      <ErrorNotice error={templates.error} retry={templates.reload} />
      <ErrorNotice error={versions.error} retry={versions.reload} />
      <ErrorNotice error={action.error} />
      <div className="form-grid">
        <SelectField
          id="choose-workflow"
          label="Шаблон"
          value={workflow}
          required
          disabled={templates.loading}
          onChange={(e) => {
            setWorkflow(e.target.value);
            setVersion("");
            setVersionPage(1);
          }}
        >
          <option value="">Выберите шаблон</option>
          {templates.result?.data.data
            .filter((w) => !w.archived)
            .map((w) => (
              <option key={w.id} value={w.id}>
                {w.name}
              </option>
            ))}
        </SelectField>
        <SelectField
          id="choose-version"
          label="Опубликованная версия"
          value={version}
          required
          disabled={!workflow || versions.loading}
          onChange={(e) => setVersion(e.target.value)}
        >
          <option value="">Выберите версию</option>
          {versions.result?.data.data.map((v) => (
            <option key={v.id} value={v.id}>
              Версия {v.version} · {v.name}
            </option>
          ))}
        </SelectField>
      </div>
      <div className="actions">
        {page > 1 && (
          <Button onClick={() => setPage((p) => p - 1)}>
            Предыдущие шаблоны
          </Button>
        )}
        {templates.result &&
          hasNext(page, 100, templates.result.data.totalItems) && (
            <Button onClick={() => setPage((p) => p + 1)}>
              Следующие шаблоны
            </Button>
          )}
        {versionPage > 1 && (
          <Button onClick={() => setVersionPage((p) => p - 1)}>
            Предыдущие версии
          </Button>
        )}
        {versions.result &&
          hasNext(versionPage, 100, versions.result.data.totalItems) && (
            <Button onClick={() => setVersionPage((p) => p + 1)}>
              Следующие версии
            </Button>
          )}
      </div>
      {!templates.loading &&
        templates.result?.data.data.filter((w) => !w.archived).length === 0 && (
          <p className="muted">
            Нет доступных шаблонов. Опубликуйте шаблон процесса в разделе
            «Шаблоны».
          </p>
        )}
      <Button
        variant="primary"
        type="submit"
        disabled={!workflow || !version || action.busy}
      >
        Назначить процесс
      </Button>
    </form>
  );
}
export function ProductionPanel({
  api,
  order,
  etag,
  identity,
  onChanged,
  navigate,
}: {
  api: ApiClient;
  order: Order;
  etag: string | null;
  identity: Identity;
  onChanged: () => void;
  navigate: (page: string) => void;
}) {
  const [page, setPage] = useState(1);
  const remote = useRemote<PageData<OrderStage>>(
    api,
    `/api/v1/orders/${order.id}/stages?page=${page}&pageSize=100`,
  );
  const [command, setCommand] = useState<Command | null>(null);
  const [fresh, setFresh] = useState<{
    status: string;
    etag: string | null;
  } | null>(null);
  const [reason, setReason] = useState("");
  const [assignee, setAssignee] = useState("");
  const [reopenStage, setReopenStage] = useState("");
  const [title, setTitle] = useState("");
  const [mode, setMode] = useState<DeadlineMode>("none");
  const [date, setDate] = useState("");
  const [instant, setInstant] = useState("");
  const [graph, setGraph] = useState<StageDraft[] | null>(null);
  const [graphTag, setGraphTag] = useState<string | null>(null);
  const action = useAction();
  const liveTag = remote.result?.etag ?? etag;
  const stages = remote.result?.data.data ?? [];
  const manage = can(identity, "orders.stages.manage", true);
  const execute = can(identity, "orders.stages.execute", true);
  const assign = can(identity, "orders.stages.assign", true);
  const lifecycle = can(identity, "orders.lifecycle.manage", true);
  const defect = can(identity, "orders.defect.manage", true);
  const locked = order.archived || order.blocked;
  const active = !locked && order.state === "active";
  const stageEditable =
    !locked && (order.state === "active" || order.state === "draft");
  const open = (cmd: Command) => {
    setFresh(null);
    setCommand(cmd);
    setReason("");
    setTitle("");
    setReopenStage("");
    setAssignee(cmd.stage?.assigneeId ?? "");
    setDate(cmd.stage?.deadlineDate ?? "");
    setInstant(toDateTimeInput(cmd.stage?.deadline ?? null));
    setMode(
      cmd.stage?.deadlineDate
        ? "date"
        : cmd.stage?.deadline
          ? "instant"
          : "none",
    );
    action.clear();
  };
  const orderActions: Command[] = [];
  if (lifecycle && !order.archived) {
    if (order.blocked)
      orderActions.push({
        kind: "order",
        action: "unblock",
        label: "Разблокировать",
        reason: true,
      });
    else {
      if (order.state === "draft" && order.workflowVersionId)
        orderActions.push({
          kind: "order",
          action: "start",
          label: "Начать заказ",
        });
      if (order.state === "active")
        orderActions.push(
          { kind: "order", action: "pause", label: "Приостановить" },
          {
            kind: "order",
            action: "complete",
            label: "Завершить заказ",
            disabled:
              remote.loading ||
              !stages.length ||
              (remote.result?.data.totalItems === stages.length &&
                stages.some(
                  (s) =>
                    s.state === "in_progress" ||
                    (s.required && s.state !== "completed"),
                )),
          },
        );
      if (order.state === "paused")
        orderActions.push({
          kind: "order",
          action: "resume",
          label: "Возобновить",
        });
      if (order.state === "completed")
        orderActions.push({
          kind: "order",
          action: "deliver",
          label: "Подтвердить выдачу",
        });
      if (["draft", "active", "paused"].includes(order.state ?? ""))
        orderActions.push({
          kind: "order",
          action: "cancel",
          label: "Отменить заказ",
          reason: true,
        });
      if (order.state === "delivered" && defect)
        orderActions.push({
          kind: "order",
          action: "reopen",
          label: "Вернуть на доработку",
          reason: true,
        });
      orderActions.push({
        kind: "order",
        action: "block",
        label: "Заблокировать",
        reason: true,
      });
    }
  }
  if (
    defect &&
    can(identity, "orders.write", true) &&
    order.state === "delivered" &&
    !locked
  )
    orderActions.push({
      kind: "correction",
      action: "correction",
      label: "Создать корректирующий заказ",
      reason: true,
    });
  function stageActions(stage: OrderStage): Command[] {
    const commands: Command[] = [];
    const mine = stage.assigneeId === identity.user.id;
    if (active && execute) {
      if (stage.state === "ready" && !stage.assigneeId)
        commands.push({
          kind: "assignment",
          stage,
          action: "claim",
          label: "Взять этап",
        });
      if (mine && !stage.accepted && ["ready", "pending"].includes(stage.state))
        commands.push({
          kind: "assignment",
          stage,
          action: "accept",
          label: "Принять назначение",
        });
      if (mine && !["completed", "skipped"].includes(stage.state))
        commands.push({
          kind: "assignment",
          stage,
          action: "refuse",
          label: "Отказаться",
          reason: true,
        });
      if (mine && stage.accepted && stage.state === "ready")
        commands.push({
          kind: "stage",
          stage,
          action: "start",
          label: "Начать",
        });
      if (mine && stage.accepted && stage.state === "in_progress")
        commands.push({
          kind: "stage",
          stage,
          action: "complete",
          label: "Завершить",
        });
    }
    if (stageEditable && !["completed", "skipped"].includes(stage.state)) {
      if (assign)
        commands.push({
          kind: "assign",
          stage,
          action: "assign",
          label: "Назначить ответственного",
        });
      if (manage)
        commands.push({
          kind: "deadline",
          stage,
          action: "deadline",
          label: "Изменить срок",
        });
    }
    if (
      manage &&
      active &&
      !stage.required &&
      ["pending", "ready"].includes(stage.state)
    )
      commands.push({
        kind: "stage",
        stage,
        action: "skip",
        label: "Пропустить",
        reason: true,
      });
    if (manage && active && stage.state === "completed")
      commands.push({
        kind: "stage",
        stage,
        action: "rework",
        label: "Вернуть на доработку",
        reason: true,
      });
    return commands;
  }
  const submit = () => {
    const commandTag = fresh?.etag ?? liveTag;
    if (!command || !commandTag) return;
    void action.run(async () => {
      const base = `/api/v1/orders/${order.id}`;
      const st = command.stage ? `${base}/stages/${command.stage.id}` : "";
      const r = command.reason ? { reason } : {};
      if (command.reason && !reason.trim()) throw new Error("Укажите причину.");
      if (command.kind === "order")
        await api.mutate(
          "POST",
          base + "/transitions",
          {
            action: command.action,
            ...r,
            ...(command.action === "reopen" ? { stageId: reopenStage } : {}),
          },
          commandTag,
        );
      else if (command.kind === "correction") {
        const result = await api.mutate<Order>(
          "POST",
          base + "/corrections",
          { title, reason },
          commandTag,
        );
        navigate(`orders/${result.data.id}`);
      } else if (command.kind === "stage")
        await api.mutate(
          "POST",
          st + "/transitions",
          { action: command.action, ...r },
          commandTag,
        );
      else if (command.kind === "assignment")
        await api.mutate(
          "POST",
          st + "/assignment/actions",
          { action: command.action, ...r },
          commandTag,
        );
      else if (command.kind === "assign")
        await api.mutate(
          "PUT",
          st + "/assignment",
          { userId: assignee },
          commandTag,
        );
      else {
        const deadline = mode === "instant" ? fromDateTimeInput(instant) : null;
        if ((mode === "instant" && !deadline) || (mode === "date" && !date))
          throw new Error("Укажите срок.");
        await api.mutate(
          "PATCH",
          st + "/deadline",
          { deadline, deadlineDate: mode === "date" ? date : null },
          commandTag,
        );
      }
      setCommand(null);
      onChanged();
    });
  };
  const loadGraph = () =>
    void action.run(async () => {
      const all: OrderStage[] = [];
      let p = 1;
      let tag: string | null = null;
      for (;;) {
        const result = await api.get<PageData<OrderStage>>(
          `/api/v1/orders/${order.id}/stages?page=${p}&pageSize=100`,
        );
        if (p === 1) tag = result.etag;
        else if (tag !== result.etag)
          throw new Error("Процесс изменился во время загрузки. Повторите.");
        all.push(...result.data.data);
        if (!hasNext(p, 100, result.data.totalItems)) break;
        p++;
      }
      setGraph(stageDrafts(all));
      setGraphTag(tag);
    });
  return (
    <Panel>
      <div className="stack">
        <div className="row-between">
          <div>
            <h2>Производственные этапы</h2>
            {order.workflowVersionId && (
              <p className="da-hint">Назначена опубликованная версия</p>
            )}
          </div>
          <Button onClick={remote.reload}>Обновить</Button>
        </div>
        <ErrorNotice error={remote.error} retry={remote.reload} />
        <ErrorNotice error={action.error} />
        {!!orderActions.length && (
          <div className="actions">
            {orderActions.map((cmd, i) => (
              <Button
                key={cmd.action}
                variant={
                  i === 0 && cmd.action !== "cancel"
                    ? "primary"
                    : cmd.action === "cancel"
                      ? "danger"
                      : "secondary"
                }
                disabled={!liveTag || action.busy || cmd.disabled}
                onClick={() => open(cmd)}
              >
                {cmd.label}
              </Button>
            ))}
          </div>
        )}
        {!locked &&
          manage &&
          order.state === "draft" &&
          can(identity, "workflows.read", true) &&
          liveTag && (
            <VersionPicker
              api={api}
              order={order}
              etag={liveTag}
              onChanged={onChanged}
            />
          )}
        {remote.loading ? (
          <Loading />
        ) : stages.length ? (
          <ol className="stage-list">
            {stages.map((stage) => (
              <li
                key={stage.id}
                className={`stage-card ${stage.needsReview ? "review" : ""}`}
              >
                <div className="stage-position">{stage.position + 1}</div>
                <div className="stage-content">
                  <div className="row-between">
                    <h3>{stage.name}</h3>
                    <div className="status-list">
                      <Badge tone={stageTone(stage)}>
                        {stageNames[stage.state]}
                      </Badge>
                      {stage.needsReview && (
                        <Badge tone="warning">Требует пересмотра</Badge>
                      )}
                      {stage.overdue && <Badge tone="error">Просрочен</Badge>}
                    </div>
                  </div>
                  <p className="muted">
                    {stage.required ? "Обязательный" : "Необязательный"} · Срок:{" "}
                    {deadlineLabel(stage)}
                  </p>
                  <p className="da-hint">
                    Зависимости:{" "}
                    {stage.dependsOnPositions.length
                      ? stage.dependsOnPositions
                          .map((p) => `этап ${p + 1}`)
                          .join(", ")
                      : "нет"}{" "}
                    ·{" "}
                    {stage.assigneeId === identity.user.id
                      ? "Вы — ответственный"
                      : stage.assigneeId
                        ? `Ответственный: ${stage.assigneeId}`
                        : "Свободный этап"}{" "}
                    · {stage.accepted ? "Принят" : "Не принят"}
                  </p>
                  <div className="actions">
                    {stageActions(stage).map((cmd) => (
                      <Button
                        key={cmd.action}
                        onClick={() => open(cmd)}
                        disabled={!liveTag || action.busy}
                      >
                        {cmd.label}
                      </Button>
                    ))}
                  </div>
                </div>
              </li>
            ))}
          </ol>
        ) : (
          !remote.error && <EmptyState title="Процесс заказа ещё не назначен" />
        )}
        {remote.result && remote.result.data.totalItems > 100 && (
          <div className="actions">
            <Button disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>
              Предыдущая страница
            </Button>
            <Button
              disabled={!hasNext(page, 100, remote.result.data.totalItems)}
              onClick={() => setPage((p) => p + 1)}
            >
              Следующая страница
            </Button>
          </div>
        )}
        {manage &&
          !locked &&
          order.workflowVersionId &&
          ["draft", "active", "paused"].includes(order.state ?? "") && (
            <Button disabled={action.busy} onClick={loadGraph}>
              Редактировать процесс заказа
            </Button>
          )}
        {graph && (
          <form
            className="stack"
            onSubmit={(e) => {
              e.preventDefault();
              void action.run(async () => {
                if (!graphTag) throw new Error("Не получена версия процесса.");
                await api.mutate(
                  "PUT",
                  `/api/v1/orders/${order.id}/stages`,
                  stagePayload(graph),
                  graphTag,
                );
                setGraph(null);
                onChanged();
              });
            }}
          >
            <h3>Редактирование графа</h3>
            <Notice>
              Сервер проверит зависимости и защищённые этапы. История
              сохраняется.
            </Notice>
            <StageEditor
              stages={graph}
              onChange={setGraph}
              disabled={action.busy}
            />
            <div className="actions">
              <Button variant="primary" type="submit" disabled={action.busy}>
                Сохранить процесс
              </Button>
              <Button onClick={() => setGraph(null)} disabled={action.busy}>
                Отмена
              </Button>
            </div>
          </form>
        )}
      </div>
      <Dialog
        open={command !== null}
        title={command?.label ?? ""}
        onCancel={() => setCommand(null)}
        busy={action.busy}
      >
        <div className="stack">
          <ErrorNotice error={action.error} />
          {action.error instanceof ApiError && action.error.status === 412 && (
            <Button
              onClick={() =>
                void action.run(async () => {
                  const result = await api.get<Order>(
                    `/api/v1/orders/${order.id}`,
                  );
                  setFresh({
                    status: result.data.externalStatus,
                    etag: result.etag,
                  });
                  remote.reload();
                })
              }
            >
              Посмотреть актуальное состояние
            </Button>
          )}
          {fresh && (
            <Notice tone="warning">
              Текущее состояние заказа: {fresh.status}. Вы можете проверить
              введённые данные и подтвердить действие повторно.
            </Notice>
          )}
          {command?.stage && <p>Этап: {command.stage.name}</p>}
          {command?.reason && (
            <TextAreaField
              id="command-reason"
              label="Причина"
              required
              maxLength={4000}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
          )}
          {command?.action === "reopen" && (
            <StageSelect
              id="reopen-stage"
              label="Этап для доработки"
              stages={stages.filter((s) => s.state === "completed")}
              value={reopenStage}
              onChange={setReopenStage}
            />
          )}
          {command?.kind === "correction" && (
            <InputField
              id="correction-title"
              label="Название нового заказа"
              value={title}
              required
              maxLength={256}
              onChange={(e) => setTitle(e.target.value)}
            />
          )}
          {command?.kind === "assign" && (
            <SelectField
              id="assign-user"
              label="Ответственный"
              value={assignee}
              required
              onChange={(e) => setAssignee(e.target.value)}
            >
              <option value="">Выберите сотрудника</option>
              {[
                ...new Set([identity.user.id, ...(order.assigneeIds ?? [])]),
              ].map((uid) => (
                <option key={uid} value={uid}>
                  {uid === identity.user.id ? identity.user.displayName : uid}
                </option>
              ))}
            </SelectField>
          )}
          {command?.kind === "deadline" && (
            <DeadlineFields
              prefix="stage-deadline"
              mode={mode}
              date={date}
              instant={instant}
              onChange={(p) => {
                if (p.mode) setMode(p.mode);
                if (p.date !== undefined) setDate(p.date);
                if (p.instant !== undefined) setInstant(p.instant);
              }}
            />
          )}
          <div className="actions">
            <Button
              variant={command?.action === "cancel" ? "danger" : "primary"}
              onClick={submit}
              disabled={
                action.busy ||
                !liveTag ||
                (!!command?.reason && !reason.trim()) ||
                (command?.action === "reopen" && !reopenStage) ||
                (command?.kind === "correction" && !title.trim()) ||
                (command?.kind === "assign" && !assignee)
              }
            >
              Подтвердить
            </Button>
            <Button onClick={() => setCommand(null)} disabled={action.busy}>
              Отмена
            </Button>
          </div>
        </div>
      </Dialog>
    </Panel>
  );
}
