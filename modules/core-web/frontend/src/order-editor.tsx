import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  Button,
  Dialog,
  InputField,
  Notice,
  Panel,
  Plus,
  SelectField,
  TextAreaField,
  X,
} from "@da/ui";
import {
  ApiClient,
  type ApiResult,
  type Characteristic,
  type FieldKind,
  type Order,
  type Scalar,
  type Visibility,
  encodeApi,
} from "./api";
import { ErrorNotice } from "./feedback";
import {
  deadlineLabel,
  fromDateTimeInput,
  int64Value,
  toDateTimeInput,
} from "./format";

const fieldNames: Record<FieldKind, string> = {
  text: "Текст",
  integer: "Целое число",
  decimal: "Десятичное число",
  boolean: "Да / нет",
  date: "Дата",
  select: "Список",
};
const visibilityNames: Record<Visibility, string> = {
  internal: "Сотрудники",
  client: "Клиент",
  partner: "Партнёр",
};
export type EditField = {
  localId: string;
  id?: string;
  name: string;
  kind: FieldKind;
  required: boolean;
  choices: string;
  originalChoices?: string[];
  visibleTo: Visibility[];
  templateDefinitionId?: string | null;
  value: string;
};
export type DeadlineMode = "none" | "date" | "instant";
export type OrderForm = {
  title: string;
  description: string;
  source: string;
  deadlineMode: DeadlineMode;
  date: string;
  instant: string;
  originalInstant: string | null;
  fields: EditField[];
};
export function fieldRow(characteristic?: Characteristic): EditField {
  const d = characteristic?.definition,
    v = characteristic?.value;
  return {
    localId: d?.id ?? crypto.randomUUID(),
    id: d?.id,
    name: d?.name ?? "",
    kind: d?.kind ?? "text",
    required: d?.required ?? false,
    choices: d?.choices.join("\n") ?? "",
    originalChoices: d?.choices,
    visibleTo: d?.visibleTo ?? ["internal"],
    templateDefinitionId: d?.templateDefinitionId,
    value: v === undefined || v === null ? "" : String(v),
  };
}
export function toForm(order?: Order): OrderForm {
  return {
    title: order?.title ?? "",
    description: order?.description ?? "",
    source: order?.source ?? "",
    deadlineMode: order?.deadlineDate
      ? "date"
      : order?.deadline
        ? "instant"
        : "none",
    date: order?.deadlineDate ?? "",
    instant: toDateTimeInput(order?.deadline ?? null),
    originalInstant: order?.deadline ?? null,
    fields: order?.characteristics.map(fieldRow) ?? [],
  };
}
function fieldValue(row: EditField): Scalar {
  if (row.value === "") return null;
  switch (row.kind) {
    case "integer":
      return int64Value(row.value);
    case "decimal":
      if (!/^[+-]?\d+(?:\.\d+)?$/.test(row.value))
        throw new Error(`Введите число в поле «${row.name}»`);
      return row.value;
    case "boolean":
      return row.value === "true";
    default:
      return row.value;
  }
}
function choicesOf(row: EditField): string[] {
  return row.originalChoices && row.choices === row.originalChoices.join("\n")
    ? row.originalChoices
    : row.choices
        .split("\n")
        .map((v) => v.trim())
        .filter(Boolean);
}
export function fieldDefinitionPayload(row: EditField) {
  if (!row.name.trim()) throw new Error("Укажите название характеристики.");
  if (!row.visibleTo.length)
    throw new Error(`Укажите видимость поля «${row.name}».`);
  const choices = row.kind === "select" ? choicesOf(row) : [];
  if (
    row.kind === "select" &&
    (!choices.length || new Set(choices).size !== choices.length)
  )
    throw new Error(`Добавьте уникальные варианты поля «${row.name}».`);
  return {
    ...(row.id ? { id: row.id } : {}),
    name: row.name,
    kind: row.kind,
    required: row.required,
    visibleTo: row.visibleTo,
    choices,
  };
}
export function orderPayload(form: OrderForm, confirmRequired: boolean) {
  if (!form.title.trim()) throw new Error("Укажите название заказа.");
  const deadline =
    form.deadlineMode === "instant"
      ? form.originalInstant &&
        toDateTimeInput(form.originalInstant) === form.instant
        ? form.originalInstant
        : fromDateTimeInput(form.instant)
      : null;
  if (form.deadlineMode === "instant" && !deadline)
    throw new Error("Укажите дату и время.");
  if (form.deadlineMode === "date" && !form.date)
    throw new Error("Укажите дату.");
  return {
    title: form.title,
    description: form.description,
    source: form.source,
    deadline,
    deadlineDate: form.deadlineMode === "date" ? form.date : null,
    characteristics: form.fields.map((row) => ({
      definition: fieldDefinitionPayload(row),
      value: fieldValue(row),
    })),
    confirmRequired,
  };
}

export function CharacteristicsEditor({
  rows,
  onChange,
  disabled = false,
  definitionsOnly = false,
}: {
  rows: EditField[];
  onChange: (rows: EditField[]) => void;
  disabled?: boolean;
  definitionsOnly?: boolean;
}) {
  const update = (id: string, patch: Partial<EditField>) =>
    onChange(
      rows.map((row) => (row.localId === id ? { ...row, ...patch } : row)),
    );
  return (
    <div className="stack">
      {rows.map((row, index) => {
        const prefix = `field-${row.localId}`,
          locked = Boolean(row.templateDefinitionId),
          choices = choicesOf(row);
        return (
          <div className="characteristic-card" key={row.localId}>
            <div className="row-between">
              <strong>
                Характеристика {index + 1}
                {locked ? " · из шаблона" : ""}
              </strong>
              {!locked && (
                <Button
                  aria-label={`Удалить характеристику ${index + 1}`}
                  onClick={() =>
                    onChange(rows.filter((f) => f.localId !== row.localId))
                  }
                  disabled={disabled}
                >
                  <X aria-hidden="true" />
                </Button>
              )}
            </div>
            <div className="form-grid">
              <InputField
                id={prefix + "-name"}
                label="Название"
                maxLength={128}
                required
                value={row.name}
                disabled={disabled || locked}
                onChange={(e) => update(row.localId, { name: e.target.value })}
              />
              <SelectField
                id={prefix + "-kind"}
                label="Тип"
                value={row.kind}
                disabled={disabled || locked}
                onChange={(e) =>
                  update(row.localId, {
                    kind: e.target.value as FieldKind,
                    value: "",
                  })
                }
              >
                {Object.entries(fieldNames).map(([v, label]) => (
                  <option key={v} value={v}>
                    {label}
                  </option>
                ))}
              </SelectField>
              {row.kind === "select" && (
                <TextAreaField
                  id={prefix + "-choices"}
                  label="Варианты выбора"
                  hint="Один вариант на строку."
                  value={row.choices}
                  disabled={disabled || locked}
                  onChange={(e) =>
                    update(row.localId, { choices: e.target.value })
                  }
                />
              )}
              {!definitionsOnly &&
                (row.kind === "boolean" || row.kind === "select" ? (
                  <SelectField
                    id={prefix + "-value"}
                    label="Значение"
                    required={row.required}
                    value={row.value}
                    disabled={disabled}
                    onChange={(e) =>
                      update(row.localId, { value: e.target.value })
                    }
                  >
                    <option value="">Не заполнено</option>
                    {(row.kind === "boolean"
                      ? [
                          ["true", "Да"],
                          ["false", "Нет"],
                        ]
                      : choices.map((v) => [v, v])
                    ).map(([v, label]) => (
                      <option key={v} value={v}>
                        {label}
                      </option>
                    ))}
                  </SelectField>
                ) : (
                  <InputField
                    id={prefix + "-value"}
                    label="Значение"
                    required={row.required}
                    type={row.kind === "date" ? "date" : "text"}
                    inputMode={
                      row.kind === "integer"
                        ? "numeric"
                        : row.kind === "decimal"
                          ? "decimal"
                          : undefined
                    }
                    value={row.value}
                    disabled={disabled}
                    onChange={(e) =>
                      update(row.localId, { value: e.target.value })
                    }
                  />
                ))}
            </div>
            <div className="checkbox-line">
              <label>
                <input
                  type="checkbox"
                  checked={row.required}
                  disabled={disabled || locked}
                  onChange={(e) =>
                    update(row.localId, { required: e.target.checked })
                  }
                />{" "}
                Обязательное поле
              </label>
            </div>
            <fieldset className="visibility">
              <legend>Кому доступно</legend>
              {(Object.keys(visibilityNames) as Visibility[]).map((v) => (
                <label key={v}>
                  <input
                    type="checkbox"
                    checked={row.visibleTo.includes(v)}
                    disabled={disabled || locked}
                    onChange={(e) =>
                      update(row.localId, {
                        visibleTo: e.target.checked
                          ? [...row.visibleTo, v]
                          : row.visibleTo.filter((x) => x !== v),
                      })
                    }
                  />{" "}
                  {visibilityNames[v]}
                </label>
              ))}
            </fieldset>
          </div>
        );
      })}
      <div>
        <Button
          onClick={() => onChange([...rows, fieldRow()])}
          disabled={disabled}
        >
          <Plus aria-hidden="true" /> Добавить характеристику
        </Button>
      </div>
    </div>
  );
}
export function DeadlineFields({
  prefix,
  mode,
  date,
  instant,
  onChange,
  disabled,
}: {
  prefix: string;
  mode: DeadlineMode;
  date: string;
  instant: string;
  onChange: (patch: {
    mode?: DeadlineMode;
    date?: string;
    instant?: string;
  }) => void;
  disabled?: boolean;
}) {
  return (
    <div className="form-grid">
      <SelectField
        id={prefix + "-mode"}
        label="Вид срока"
        value={mode}
        disabled={disabled}
        onChange={(e) => onChange({ mode: e.target.value as DeadlineMode })}
      >
        <option value="none">Не установлен</option>
        <option value="date">Календарная дата</option>
        <option value="instant">Дата и время (МСК)</option>
      </SelectField>
      {mode === "date" && (
        <InputField
          id={prefix + "-date"}
          label="Срок"
          type="date"
          value={date}
          disabled={disabled}
          required
          onChange={(e) => onChange({ date: e.target.value })}
        />
      )}
      {mode === "instant" && (
        <InputField
          id={prefix + "-instant"}
          label="Срок, МСК"
          type="datetime-local"
          value={instant}
          disabled={disabled}
          required
          onChange={(e) => onChange({ instant: e.target.value })}
        />
      )}
    </div>
  );
}

export function OrderEditor({
  api,
  initial,
  onSaved,
  onCancel,
}: {
  api: ApiClient;
  initial?: ApiResult<Order>;
  onSaved: (result: ApiResult<Order>, close: boolean) => void;
  onCancel: () => void;
}) {
  const [form, setForm] = useState(() => toForm(initial?.data));
  const [tag, setTag] = useState(initial?.etag ?? null);
  const [ack, setAck] = useState(() => encodeApi(toForm(initial?.data)));
  const [status, setStatus] = useState<"idle" | "saving" | "saved">("idle");
  const [error, setError] = useState<unknown>(null);
  const [latest, setLatest] = useState<ApiResult<Order> | null>(null);
  const [confirmClose, setConfirmClose] = useState<"reload" | "close" | null>(
    null,
  );
  const lastConfirm = useRef(true);
  const mounted = useRef(true);
  const saving = useRef(false);
  const serialized = encodeApi(form);
  const dirty = serialized !== ack;
  const autoBlocked = useRef("");
  const current = useRef({ form, tag, serialized, onSaved });
  current.current = { form, tag, serialized, onSaved };
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  const path = initial ? `/api/v1/orders/${initial.data.id}` : "/api/v1/orders";
  const update = (patch: Partial<OrderForm>) =>
    setForm((f) => ({ ...f, ...patch }));
  async function save(confirm: boolean) {
    if (saving.current) return;
    const captured = current.current;
    let payload: ReturnType<typeof orderPayload>;
    try {
      payload = orderPayload(captured.form, confirm);
    } catch (e) {
      if (confirm) setError(e);
      return;
    }
    if (initial && !captured.tag) {
      setError(
        new Error("Версия заказа не получена. Сначала обновите данные."),
      );
      return;
    }
    saving.current = true;
    lastConfirm.current = confirm;
    setStatus("saving");
    setError(null);
    try {
      const result = await api.mutate<Order>(
        initial ? "PATCH" : "POST",
        path,
        payload,
        captured.tag,
      );
      if (!mounted.current) return;
      const next = toForm(result.data);
      setForm(next);
      setAck(encodeApi(next));
      setTag(result.etag);
      setStatus("saved");
      autoBlocked.current = "";
      setLatest(null);
      captured.onSaved(result, confirm || !initial);
    } catch (e) {
      if (mounted.current) {
        setError(e);
        autoBlocked.current = captured.serialized;
        setStatus("idle");
      }
    } finally {
      saving.current = false;
    }
  }
  useEffect(() => {
    // Autosave existing drafts only, with the same API and explicit acknowledgement.
    if (
      !initial ||
      initial.data.state !== "draft" ||
      !dirty ||
      status === "saving" ||
      latest ||
      serialized === autoBlocked.current ||
      error
    )
      return;
    const timer = setTimeout(() => {
      void save(false);
    }, 800);
    return () => clearTimeout(timer);
    // save reads the latest form and revision via a ref.
  }, [serialized, dirty, status, initial, latest, error]);
  async function inspectLatest() {
    try {
      setLatest(await api.get<Order>(path));
    } catch (e) {
      setError(e);
    }
  }
  return (
    <Panel>
      <div className="row-between">
        <h2>{initial ? "Редактирование заказа" : "Новый заказ"}</h2>
        <span role="status" className="da-hint">
          {status === "saving"
            ? "Сохранение на сервере…"
            : status === "saved" && !dirty
              ? "Сохранено сервером"
              : dirty
                ? "Есть изменения"
                : "Без изменений"}
        </span>
      </div>
      <form
        className="stack form-section"
        onSubmit={(e: FormEvent) => {
          e.preventDefault();
          void save(true);
        }}
      >
        <ErrorNotice error={error} />
        {Boolean(error) && initial && (
          <div className="actions">
            <Button
              onClick={() => void inspectLatest()}
              disabled={status === "saving"}
            >
              Посмотреть актуальные данные
            </Button>
            <Button
              onClick={() => {
                autoBlocked.current = "";
                setError(null);
                void save(lastConfirm.current);
              }}
              disabled={status === "saving"}
            >
              Повторить сохранение
            </Button>
          </div>
        )}
        {latest && (
          <Notice tone="warning" title="Актуальная версия заказа">
            <p>
              {latest.data.title} · срок {deadlineLabel(latest.data)}
            </p>
            <p>
              Ваша форма сохранена ниже. Чтобы избежать перезаписи, загрузите
              актуальную версию и внесите изменения повторно.
            </p>
            <Button onClick={() => setConfirmClose("reload")}>
              Загрузить актуальную версию
            </Button>
          </Notice>
        )}
        <fieldset className="editor-fields" disabled={status === "saving"}>
          <InputField
            id="order-title"
            label="Название заказа"
            value={form.title}
            maxLength={256}
            required
            onChange={(e) => update({ title: e.target.value })}
          />
          <TextAreaField
            id="order-description"
            label="Описание"
            value={form.description}
            maxLength={10000}
            onChange={(e) => update({ description: e.target.value })}
          />
          <InputField
            id="order-source"
            label="Источник заказа"
            value={form.source}
            maxLength={128}
            onChange={(e) => update({ source: e.target.value })}
          />
          <DeadlineFields
            prefix="order-deadline"
            mode={form.deadlineMode}
            date={form.date}
            instant={form.instant}
            onChange={(p) =>
              update({
                ...("mode" in p ? { deadlineMode: p.mode } : {}),
                ...("date" in p ? { date: p.date } : {}),
                ...("instant" in p ? { instant: p.instant } : {}),
              })
            }
          />
          <h3>Характеристики</h3>
          <CharacteristicsEditor
            rows={form.fields}
            onChange={(fields) => update({ fields })}
            disabled={status === "saving"}
          />
        </fieldset>
        <div className="actions">
          <Button
            variant="primary"
            type="submit"
            disabled={status === "saving" || !!latest}
          >
            {initial ? "Сохранить заказ" : "Создать заказ"}
          </Button>
          <Button
            onClick={() => (dirty ? setConfirmClose("close") : onCancel())}
            disabled={status === "saving"}
          >
            Отмена
          </Button>
        </div>
      </form>
      <Dialog
        open={confirmClose !== null}
        title={
          confirmClose === "reload"
            ? "Загрузить актуальные данные?"
            : "Закрыть редактор?"
        }
        onCancel={() => setConfirmClose(null)}
      >
        <p>Несохранённые изменения формы будут потеряны.</p>
        <div className="actions">
          <Button
            variant="primary"
            onClick={() => {
              setConfirmClose(null);
              if (confirmClose === "reload" && latest) {
                const next = toForm(latest.data);
                setForm(next);
                setAck(encodeApi(next));
                setTag(latest.etag);
                setLatest(null);
                setError(null);
                autoBlocked.current = "";
              } else onCancel();
            }}
          >
            Продолжить
          </Button>
          <Button onClick={() => setConfirmClose(null)}>Отмена</Button>
        </div>
      </Dialog>
    </Panel>
  );
}
