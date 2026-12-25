import { createContext, useContext, useState, type ReactNode } from "react";
import { Button, Notice } from "@da/ui";
import {
  ApiClient,
  can,
  type ApiResult,
  type Identity,
  useAction,
  useRemote,
} from "./api";
import { ErrorNotice } from "./feedback";

export const blocks = [
  "overview",
  "participants",
  "production",
  "materials",
  "discussions",
  "history",
  "related",
] as const;
export type Block = (typeof blocks)[number];
export type Preferences = {
  order: Block[];
  collapsed: Block[];
  sidebarCollapsed: boolean;
};
type PreferenceView = { revision: number | bigint; data: Preferences };
export const defaultPreferences: Preferences = {
  order: [...blocks],
  collapsed: [],
  sidebarCollapsed: false,
};
type Context = {
  value: Preferences;
  editable: boolean;
  busy: boolean;
  pending: boolean;
  save: (data: Preferences) => void;
};
const PreferencesContext = createContext<Context>({
  value: defaultPreferences,
  editable: false,
  busy: false,
  pending: false,
  save: () => undefined,
});
export const usePreferences = () => useContext(PreferencesContext);

export function PreferencesProvider({
  api,
  identity,
  children,
}: {
  api: ApiClient;
  identity: Identity;
  children: ReactNode;
}) {
  const read = can(identity, "workspace.preferences.read");
  const write = can(identity, "workspace.preferences.write");
  const remote = useRemote<PreferenceView>(
    api,
    read ? "/api/v1/me/preferences" : null,
  );
  const [ack, setAck] = useState<ApiResult<PreferenceView> | null>(null);
  const [draft, setDraft] = useState<Preferences | null>(null);
  const action = useAction();
  const result = read ? (ack ?? remote.result) : null;
  const value = read
    ? (draft ?? result?.data.data ?? defaultPreferences)
    : defaultPreferences;
  const save = (data: Preferences) => {
    if (!read || !write || !result?.etag || action.busy) return;
    setDraft(data);
    void action.run(async () => {
      const next = await api.mutate<PreferenceView>(
        "PUT",
        "/api/v1/me/preferences",
        data,
        result.etag,
      );
      setAck(next);
      setDraft(null);
    });
  };
  return (
    <PreferencesContext.Provider
      value={{
        value,
        editable: read && write && !!result?.etag,
        busy: action.busy,
        pending: !!draft,
        save,
      }}
    >
      {read && Boolean(remote.error) && (
        <ErrorNotice error={remote.error} retry={remote.reload} />
      )}
      {action.error != null && (
        <div className="preferences-feedback">
          <ErrorNotice error={action.error} />
          <div className="actions">
            <Button
              onClick={() => {
                setAck(null);
                remote.reload();
                action.clear();
              }}
            >
              Загрузить текущие настройки
            </Button>
            {draft && (
              <Button
                disabled={!result?.etag || action.busy}
                onClick={() => save(draft)}
              >
                Повторить сохранение
              </Button>
            )}
            <Button
              onClick={() => {
                setDraft(null);
                action.clear();
              }}
            >
              Отменить несохранённые
            </Button>
          </div>
        </div>
      )}
      {draft && action.busy && <Notice>Сохраняем личные настройки…</Notice>}
      {draft && !action.busy && !action.error && (
        <Notice tone="warning">
          Есть несохранённые настройки.{" "}
          <Button disabled={!result?.etag} onClick={() => save(draft)}>
            Сохранить
          </Button>
          <Button onClick={() => setDraft(null)}>Отменить</Button>
        </Notice>
      )}
      {children}
    </PreferencesContext.Provider>
  );
}
