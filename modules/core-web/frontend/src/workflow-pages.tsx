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
  Plus,
  SelectField,
  Table,
} from "@da/ui";
import {
  type ApiClient,
  can,
  type FieldDefinition,
  type Identity,
  type PageData,
  type Workflow,
  type WorkflowVersion,
  useAction,
  useRemote,
} from "./api";
import { ErrorNotice } from "./feedback";
import { dateLabel } from "./format";
import {
  CharacteristicsEditor,
  fieldRow,
  fieldDefinitionPayload,
  type EditField,
} from "./order-editor";
import { PageNav } from "./order-pages";
import {
  StageEditor,
  newStage,
  stageDrafts,
  stagePayload,
  type StageDraft,
} from "./stage-editor";

type Navigate = (page: string) => void;
export function Workflows({
  api,
  identity,
  navigate,
}: {
  api: ApiClient;
  identity: Identity;
  navigate: Navigate;
}) {
  const [page, setPage] = useState(1);
  const remote = useRemote<PageData<Workflow>>(
    api,
    can(identity, "workflows.read", true)
      ? `/api/v1/workflows?page=${page}&pageSize=20`
      : null,
  );
  if (!can(identity, "workflows.read", true))
    return <Notice tone="warning">Нет доступа к шаблонам.</Notice>;
  return (
    <div className="stack">
      <header className="page-heading">
        <div>
          <p className="eyebrow">Настройки</p>
          <h1>Шаблоны процессов</h1>
          <p className="muted">
            Редактируйте граф и публикуйте неизменяемые версии.
          </p>
        </div>
        {can(identity, "workflows.write", true) && (
          <Button variant="primary" onClick={() => navigate("workflows/new")}>
            <Plus aria-hidden="true" /> Создать шаблон
          </Button>
        )}
      </header>
      <Panel>
        {remote.loading ? (
          <Loading />
        ) : remote.error ? (
          <ErrorNotice error={remote.error} retry={remote.reload} />
        ) : remote.result?.data.data.length ? (
          <>
            <div className="desktop-table">
              <Table
                caption="Шаблоны процессов"
                headers={["Шаблон", "Этапов", "Состояние", "Действия"]}
              >
                {remote.result.data.data.map((w) => (
                  <tr key={w.id}>
                    <td>
                      <a href={`#workflows/${w.id}`}>{w.name}</a>
                    </td>
                    <td>{w.stages.length}</td>
                    <td>
                      <Badge tone={w.archived ? "neutral" : "success"}>
                        {w.archived ? "Архив" : "Доступен"}
                      </Badge>
                    </td>
                    <td>
                      <Button onClick={() => navigate(`workflows/${w.id}`)}>
                        Открыть
                      </Button>
                    </td>
                  </tr>
                ))}
              </Table>
            </div>
            <div className="mobile-list">
              {remote.result.data.data.map((w) => (
                <article className="order-list-card" key={w.id}>
                  <h3>
                    <a href={`#workflows/${w.id}`}>{w.name}</a>
                  </h3>
                  <p>
                    Этапов: {w.stages.length} ·{" "}
                    {w.archived ? "Архив" : "Доступен"}
                  </p>
                  <Button onClick={() => navigate(`workflows/${w.id}`)}>
                    Открыть
                  </Button>
                </article>
              ))}
            </div>
          </>
        ) : (
          <EmptyState title="Нет шаблонов" />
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
    </div>
  );
}
export function NewWorkflow({
  api,
  identity,
  navigate,
}: {
  api: ApiClient;
  identity: Identity;
  navigate: Navigate;
}) {
  const [name, setName] = useState("");
  const [stages, setStages] = useState<StageDraft[]>(() => [newStage()]);
  const action = useAction();
  if (!can(identity, "workflows.write", true))
    return <Notice tone="warning">Нет права создавать шаблон.</Notice>;
  return (
    <div className="stack">
      <a href="#workflows">Все шаблоны</a>
      <h1>Новый шаблон</h1>
      <Panel>
        <form
          className="stack"
          onSubmit={(e) => {
            e.preventDefault();
            void action.run(async () => {
              const result = await api.mutate<Workflow>(
                "POST",
                "/api/v1/workflows",
                { name, stages: stagePayload(stages) },
              );
              navigate(`workflows/${result.data.id}`);
            });
          }}
        >
          <ErrorNotice error={action.error} />
          <InputField
            id="workflow-name"
            label="Название шаблона"
            value={name}
            onChange={(e) => setName(e.target.value)}
            required
            maxLength={128}
          />
          <h3>Этапы и зависимости</h3>
          <StageEditor
            stages={stages}
            onChange={setStages}
            disabled={action.busy}
          />
          <div className="actions">
            <Button variant="primary" type="submit" disabled={action.busy}>
              Создать шаблон
            </Button>
            <Button onClick={() => navigate("workflows")}>Отмена</Button>
          </div>
        </form>
      </Panel>
    </div>
  );
}

function TemplateEditor({
  api,
  workflow,
  etag,
  onChanged,
  onCancel,
}: {
  api: ApiClient;
  workflow: Workflow;
  etag: string | null;
  onChanged: () => void;
  onCancel: () => void;
}) {
  const [name, setName] = useState(workflow.name);
  const [stages, setStages] = useState(() => stageDrafts(workflow.stages));
  const action = useAction();
  return (
    <Panel>
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault();
          void action.run(async () => {
            if (!etag) throw new Error("Не получена версия шаблона.");
            await api.mutate(
              "PATCH",
              `/api/v1/workflows/${workflow.id}`,
              { name, stages: stagePayload(stages) },
              etag,
            );
            onChanged();
          });
        }}
      >
        <h2>Редактор шаблона</h2>
        <ErrorNotice error={action.error} />
        <InputField
          id="template-name"
          label="Название"
          required
          maxLength={128}
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
        <StageEditor
          stages={stages}
          onChange={setStages}
          disabled={action.busy}
        />
        <div className="actions">
          <Button variant="primary" type="submit" disabled={action.busy}>
            Сохранить шаблон
          </Button>
          <Button onClick={onCancel} disabled={action.busy}>
            Отмена
          </Button>
        </div>
      </form>
    </Panel>
  );
}
function DefinitionEditor({
  api,
  id,
  canEdit,
  onChanged,
}: {
  api: ApiClient;
  id: string;
  canEdit: boolean;
  onChanged: () => void;
}) {
  const remote = useRemote<{
    workflowId: string;
    definitions: FieldDefinition[];
  }>(api, `/api/v1/workflows/${id}/field-definitions`);
  const [rows, setRows] = useState<EditField[] | null>(null);
  const action = useAction();
  return (
    <Panel>
      <div className="row-between">
        <h2>Поля шаблона</h2>
        {canEdit && remote.result && !rows && (
          <Button
            onClick={() =>
              setRows(
                remote.result!.data.definitions.map((definition) =>
                  fieldRow({ definition, value: null }),
                ),
              )
            }
          >
            Редактировать поля
          </Button>
        )}
      </div>
      {remote.loading ? (
        <Loading />
      ) : remote.error ? (
        <ErrorNotice error={remote.error} retry={remote.reload} />
      ) : rows ? (
        <form
          className="stack"
          onSubmit={(e) => {
            e.preventDefault();
            void action.run(async () => {
              if (!remote.result?.etag)
                throw new Error("Не получена версия полей.");
              const body = rows.map(fieldDefinitionPayload);
              await api.mutate(
                "PUT",
                `/api/v1/workflows/${id}/field-definitions`,
                body,
                remote.result.etag,
              );
              setRows(null);
              onChanged();
            });
          }}
        >
          <ErrorNotice error={action.error} />
          <CharacteristicsEditor
            rows={rows}
            onChange={setRows}
            definitionsOnly
            disabled={action.busy}
          />
          <div className="actions">
            <Button variant="primary" type="submit" disabled={action.busy}>
              Сохранить поля
            </Button>
            <Button onClick={() => setRows(null)} disabled={action.busy}>
              Отмена
            </Button>
          </div>
        </form>
      ) : remote.result?.data.definitions.length ? (
        <ul className="plain-list">
          {remote.result.data.definitions.map((d) => (
            <li key={d.id}>
              <strong>{d.name}</strong> · {d.kind}{" "}
              {d.required ? "· обязательное" : ""}
            </li>
          ))}
        </ul>
      ) : (
        <EmptyState title="Поля пока не заданы" />
      )}
    </Panel>
  );
}
export function WorkflowDetail({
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
  const remote = useRemote<Workflow>(api, `/api/v1/workflows/${id}`);
  const [page, setPage] = useState(1);
  const versions = useRemote<PageData<WorkflowVersion>>(
    api,
    `/api/v1/workflows/${id}/versions?page=${page}&pageSize=20`,
  );
  const [edit, setEdit] = useState(false);
  const [confirm, setConfirm] = useState<"publish" | "archive" | null>(null);
  const [selected, setSelected] = useState<WorkflowVersion | null>(null);
  const [epoch, setEpoch] = useState(0);
  const action = useAction();
  const workflow = remote.result?.data,
    etag = remote.result?.etag;
  const changed = () => {
    setEdit(false);
    setEpoch((e) => e + 1);
    remote.reload();
    versions.reload();
  };
  if (!can(identity, "workflows.read", true))
    return <Notice tone="warning">Нет доступа к шаблонам.</Notice>;
  if (!workflow)
    return remote.loading ? (
      <Loading />
    ) : (
      <ErrorNotice error={remote.error} retry={remote.reload} />
    );
  const writable = can(identity, "workflows.write", true) && !workflow.archived;
  return (
    <div className="stack">
      <a href="#workflows">Все шаблоны</a>
      <header className="page-heading">
        <div>
          <p className="eyebrow">Процесс</p>
          <h1>{workflow.name}</h1>
          <Badge tone={workflow.archived ? "neutral" : "success"}>
            {workflow.archived ? "Архив" : "Доступен"}
          </Badge>
        </div>
        {writable && !edit && (
          <div className="actions">
            <Button variant="primary" onClick={() => setConfirm("publish")}>
              Опубликовать версию
            </Button>
            <Button onClick={() => setEdit(true)}>Редактировать</Button>
            <Button onClick={() => setConfirm("archive")}>В архив</Button>
          </div>
        )}
      </header>
      {edit ? (
        <TemplateEditor
          api={api}
          workflow={workflow}
          etag={etag ?? null}
          onChanged={changed}
          onCancel={() => setEdit(false)}
        />
      ) : (
        <>
          <Panel>
            <h2>Этапы черновика</h2>
            <ol className="stage-list">
              {workflow.stages.map((s) => (
                <li key={s.id} className="stage-card">
                  <div className="stage-position">{s.position + 1}</div>
                  <div>
                    <h3>{s.name}</h3>
                    <p>
                      {s.required ? "Обязательный" : "Необязательный"} ·{" "}
                      {s.dependsOnPositions.length
                        ? `Зависит от ${s.dependsOnPositions.map((p) => p + 1).join(", ")}`
                        : "Независимый этап"}
                    </p>
                    <p className="da-hint">{s.externalStatus}</p>
                  </div>
                </li>
              ))}
            </ol>
          </Panel>
          <DefinitionEditor
            key={epoch}
            api={api}
            id={id}
            canEdit={writable}
            onChanged={changed}
          />
          <Panel>
            <h2>Опубликованные версии</h2>
            {versions.loading ? (
              <Loading />
            ) : versions.error ? (
              <ErrorNotice error={versions.error} retry={versions.reload} />
            ) : versions.result?.data.data.length ? (
              <ul className="plain-list">
                {versions.result.data.data.map((v) => (
                  <li className="row-between" key={v.id}>
                    <div>
                      <strong>
                        Версия {v.version} · {v.name}
                      </strong>
                      <p className="muted">
                        {dateLabel(v.publishedAt)} · этапов {v.stages.length}
                      </p>
                    </div>
                    <Button onClick={() => setSelected(v)}>Просмотреть</Button>
                  </li>
                ))}
              </ul>
            ) : (
              <EmptyState title="Версии ещё не опубликованы" />
            )}
            {versions.result && (
              <PageNav
                page={page}
                total={versions.result.data.totalItems}
                pageSize={20}
                onPage={setPage}
              />
            )}
          </Panel>
        </>
      )}
      <Dialog
        open={selected !== null}
        title={`Версия ${selected?.version ?? ""}`}
        onCancel={() => setSelected(null)}
      >
        <div className="stack">
          <Notice>Опубликованный снимок неизменяем.</Notice>
          <ol className="plain-list">
            {selected?.stages.map((s) => (
              <li key={s.id}>
                {s.position + 1}. {s.name} ·{" "}
                {s.required ? "Обязательный" : "Необязательный"}
              </li>
            ))}
          </ol>
          <p>Характеристик: {selected?.fieldDefinitions.length ?? 0}</p>
          <Button onClick={() => setSelected(null)}>Закрыть</Button>
        </div>
      </Dialog>
      <Dialog
        open={confirm !== null}
        title={
          confirm === "publish"
            ? "Опубликовать версию?"
            : "Архивировать шаблон?"
        }
        onCancel={() => setConfirm(null)}
        busy={action.busy}
      >
        <div className="stack">
          <ErrorNotice error={action.error} />
          <p>
            {confirm === "publish"
              ? "Будет создан неизменяемый снимок черновика. Существующие заказы не изменятся."
              : "Существующие заказы и опубликованные версии сохранятся."}
          </p>
          <div className="actions">
            <Button
              variant="primary"
              disabled={action.busy || !etag}
              onClick={() =>
                void action.run(async () => {
                  await api.mutate(
                    "POST",
                    `/api/v1/workflows/${id}/${confirm}`,
                    undefined,
                    etag,
                  );
                  setConfirm(null);
                  changed();
                })
              }
            >
              Подтвердить
            </Button>
            <Button onClick={() => setConfirm(null)}>Отмена</Button>
          </div>
        </div>
      </Dialog>
      <Button onClick={() => navigate("workflows")}>К списку шаблонов</Button>
    </div>
  );
}

type NumberPolicy = {
  prefix: string;
  separator: string;
  year: boolean;
  month: boolean;
  width: number;
  reset: "never" | "year" | "month";
};
export function Numbering({
  api,
  identity,
}: {
  api: ApiClient;
  identity: Identity;
}) {
  const remote = useRemote<NumberPolicy>(
    api,
    can(identity, "orders.numbering.manage", true)
      ? "/api/v1/orders/numbering-settings"
      : null,
  );
  const [draft, setDraft] = useState<NumberPolicy | null>(null);
  const action = useAction();
  const value = draft ?? remote.result?.data;
  if (!can(identity, "orders.numbering.manage", true))
    return <Notice tone="warning">Нет доступа к нумерации.</Notice>;
  if (!value)
    return remote.loading ? (
      <Loading />
    ) : (
      <ErrorNotice error={remote.error} retry={remote.reload} />
    );
  const edit = (patch: Partial<NumberPolicy>) =>
    setDraft({ ...value, ...patch });
  return (
    <div className="stack">
      <h1>Нумерация заказов</h1>
      <Panel>
        <form
          className="stack"
          onSubmit={(e) => {
            e.preventDefault();
            void action.run(async () => {
              await api.mutate(
                "PATCH",
                "/api/v1/orders/numbering-settings",
                value,
                remote.result?.etag,
              );
              setDraft(null);
              remote.reload();
            });
          }}
        >
          <Notice>
            Настройка влияет только на будущие номера. Выданные номера никогда
            не переиспользуются.
          </Notice>
          <ErrorNotice error={action.error} />
          <div className="form-grid">
            <InputField
              id="number-prefix"
              label="Префикс"
              maxLength={64}
              value={value.prefix}
              onChange={(e) => edit({ prefix: e.target.value })}
            />
            <InputField
              id="number-separator"
              label="Разделитель"
              maxLength={8}
              value={value.separator}
              onChange={(e) => edit({ separator: e.target.value })}
            />
            <InputField
              id="number-width"
              label="Минимум цифр"
              type="number"
              min={1}
              max={18}
              value={value.width}
              onChange={(e) => edit({ width: Number(e.target.value) })}
            />
            <SelectField
              id="number-reset"
              label="Сброс счётчика"
              value={value.reset}
              onChange={(e) =>
                edit({ reset: e.target.value as NumberPolicy["reset"] })
              }
            >
              <option value="never">Никогда</option>
              <option value="year">Ежегодно</option>
              <option value="month">Ежемесячно</option>
            </SelectField>
          </div>
          <fieldset className="visibility">
            <legend>Включить в номер</legend>
            <label>
              <input
                type="checkbox"
                checked={value.year}
                onChange={(e) => edit({ year: e.target.checked })}
              />{" "}
              Год
            </label>
            <label>
              <input
                type="checkbox"
                checked={value.month}
                onChange={(e) => edit({ month: e.target.checked })}
              />{" "}
              Месяц
            </label>
          </fieldset>
          <Button
            variant="primary"
            type="submit"
            disabled={action.busy || !draft}
          >
            Сохранить формат
          </Button>
        </form>
      </Panel>
    </div>
  );
}
