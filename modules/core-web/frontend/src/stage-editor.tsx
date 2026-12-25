import { Button, InputField, Plus, SelectField, X } from "@da/ui";
import type { ApprovalMode, Stage } from "./api";

export type StageDraft = {
  localId: string;
  id?: string;
  name: string;
  externalStatus: string;
  required: boolean;
  readiness: Stage["readiness"];
  dependencies: string[];
  approvalMode?: ApprovalMode | null;
};
export function stageDrafts(stages: Stage[]): StageDraft[] {
  const keys = new Map(stages.map((s) => [s.position, s.id]));
  return stages.map((s) => ({
    localId: s.id,
    id: s.id,
    name: s.name,
    externalStatus: s.externalStatus,
    required: s.required,
    readiness: s.readiness,
    approvalMode: s.approvalMode,
    dependencies: s.dependsOnPositions
      .map((p) => keys.get(p))
      .filter((v): v is string => !!v),
  }));
}
export function newStage(): StageDraft {
  return {
    localId: crypto.randomUUID(),
    name: "",
    externalStatus: "В работе",
    required: true,
    readiness: ["manual"],
    dependencies: [],
  };
}
export function stagePayload(stages: StageDraft[]) {
  if (!stages.length) throw new Error("Добавьте хотя бы один этап.");
  const positions = new Map(stages.map((s, i) => [s.localId, i]));
  const byId = new Map(stages.map((s) => [s.localId, s]));
  if (byId.size !== stages.length) throw new Error("Повтор этапа.");
  const remaining = new Map(
    stages.map((s) => [s.localId, new Set(s.dependencies)]),
  );
  const followers = new Map<string, string[]>();
  const ready: string[] = [];
  for (const s of stages) {
    if (
      s.dependencies.some((d) => d === s.localId || !byId.has(d)) ||
      new Set(s.dependencies).size !== s.dependencies.length
    )
      throw new Error("Некорректная зависимость этапа.");
    if (s.dependencies.length === 0) ready.push(s.localId);
    for (const d of s.dependencies)
      followers.set(d, [...(followers.get(d) ?? []), s.localId]);
  }
  for (let i = 0; i < ready.length; i++)
    for (const child of followers.get(ready[i]!) ?? []) {
      const dependencies = remaining.get(child)!;
      dependencies.delete(ready[i]!);
      if (dependencies.size === 0) ready.push(child);
    }
  if (ready.length !== stages.length)
    throw new Error("Граф содержит цикл зависимостей.");
  return stages.map((s, i) => {
    if (!s.name.trim() || !s.externalStatus.trim() || !s.readiness.length)
      throw new Error(`Заполните этап ${i + 1}.`);
    const dependsOnPositions = s.dependencies.map((d) => positions.get(d));
    if (dependsOnPositions.some((d) => d === undefined))
      throw new Error("Некорректная зависимость.");
    return {
      ...(s.id ? { id: s.id } : {}),
      name: s.name,
      externalStatus: s.externalStatus,
      position: i,
      required: s.required,
      readiness: s.readiness,
      ...(s.approvalMode !== undefined ? { approvalMode: s.approvalMode } : {}),
      dependsOnPositions,
    };
  });
}
const readinessNames: Record<Stage["readiness"][number], string> = {
  manual: "Подтверждение исполнителем",
  materials: "Готовность материалов (модуль B)",
  approvals: "Согласование материалов",
};
export function StageEditor({
  stages,
  onChange,
  disabled = false,
}: {
  stages: StageDraft[];
  onChange: (stages: StageDraft[]) => void;
  disabled?: boolean;
}) {
  const patch = (key: string, partial: Partial<StageDraft>) =>
    onChange(stages.map((s) => (s.localId === key ? { ...s, ...partial } : s)));
  const move = (i: number, offset: number) => {
    const copy = [...stages];
    const a = copy[i],
      b = copy[i + offset];
    if (!a || !b) return;
    copy[i] = b;
    copy[i + offset] = a;
    onChange(copy);
  };
  return (
    <div className="stack">
      {stages.map((stage, i) => (
        <div className="stage-editor-card" key={stage.localId}>
          <div className="row-between">
            <strong>Этап {i + 1}</strong>
            <div className="actions">
              <Button
                disabled={disabled || i === 0}
                onClick={() => move(i, -1)}
              >
                Выше
              </Button>
              <Button
                disabled={disabled || i === stages.length - 1}
                onClick={() => move(i, 1)}
              >
                Ниже
              </Button>
              <Button
                aria-label={`Удалить этап ${i + 1}`}
                disabled={disabled || stages.length <= 1}
                onClick={() =>
                  onChange(
                    stages
                      .filter((s) => s.localId !== stage.localId)
                      .map((s) => ({
                        ...s,
                        dependencies: s.dependencies.filter(
                          (d) => d !== stage.localId,
                        ),
                      })),
                  )
                }
              >
                <X aria-hidden="true" />
              </Button>
            </div>
          </div>
          <div className="form-grid">
            <InputField
              id={`stage-name-${stage.localId}`}
              label="Название этапа"
              value={stage.name}
              required
              maxLength={128}
              disabled={disabled}
              onChange={(e) => patch(stage.localId, { name: e.target.value })}
            />
            <InputField
              id={`stage-status-${stage.localId}`}
              label="Внешний статус"
              value={stage.externalStatus}
              required
              maxLength={128}
              disabled={disabled}
              onChange={(e) =>
                patch(stage.localId, { externalStatus: e.target.value })
              }
            />
          </div>
          <label className="checkbox-line">
            <input
              type="checkbox"
              checked={stage.required}
              disabled={disabled}
              onChange={(e) =>
                patch(stage.localId, { required: e.target.checked })
              }
            />{" "}
            Обязательный этап
          </label>
          <fieldset className="visibility">
            <legend>Зависимости</legend>
            {stages.filter((s) => s.localId !== stage.localId).length ? (
              stages
                .filter((s) => s.localId !== stage.localId)
                .map((dep) => (
                  <label key={dep.localId}>
                    <input
                      type="checkbox"
                      checked={stage.dependencies.includes(dep.localId)}
                      disabled={disabled}
                      onChange={(e) =>
                        patch(stage.localId, {
                          dependencies: e.target.checked
                            ? [...stage.dependencies, dep.localId]
                            : stage.dependencies.filter(
                                (d) => d !== dep.localId,
                              ),
                        })
                      }
                    />
                    {dep.name || "Без названия"}
                  </label>
                ))
            ) : (
              <span className="da-hint">Независимый этап</span>
            )}
          </fieldset>
          <fieldset className="visibility">
            <legend>Условия готовности</legend>
            {(Object.keys(readinessNames) as Stage["readiness"]).map((kind) => (
              <label key={kind}>
                <input
                  type="checkbox"
                  checked={stage.readiness.includes(kind)}
                  disabled={disabled}
                  onChange={(e) =>
                    patch(stage.localId, {
                      readiness: e.target.checked
                        ? [...stage.readiness, kind]
                        : stage.readiness.filter((r) => r !== kind),
                    })
                  }
                />
                {readinessNames[kind]}
              </label>
            ))}
          </fieldset>
          <SelectField
            id={`approval-${stage.localId}`}
            label="Режим согласования"
            value={stage.approvalMode ?? ""}
            disabled={disabled}
            onChange={(e) =>
              patch(stage.localId, {
                approvalMode: (e.target.value || null) as ApprovalMode | null,
              })
            }
          >
            <option value="">Не задано</option>
            <option value="none">Не требуется</option>
            <option value="employee">Сотрудник</option>
            <option value="client">Клиент</option>
            <option value="both">Сотрудник и клиент</option>
          </SelectField>
        </div>
      ))}
      <div>
        <Button
          onClick={() => onChange([...stages, newStage()])}
          disabled={disabled}
        >
          <Plus aria-hidden="true" /> Добавить этап
        </Button>
      </div>
    </div>
  );
}
export function StageSelect({
  id,
  label,
  stages,
  value,
  onChange,
}: {
  id: string;
  label: string;
  stages: Stage[];
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <SelectField
      id={id}
      label={label}
      value={value}
      required
      onChange={(e) => onChange(e.target.value)}
    >
      <option value="">Выберите этап</option>
      {stages.map((s) => (
        <option key={s.id} value={s.id}>
          {s.name}
        </option>
      ))}
    </SelectField>
  );
}
