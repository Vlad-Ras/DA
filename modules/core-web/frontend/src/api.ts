import { isInteger, parse, stringify } from "lossless-json";
import { useCallback, useEffect, useState } from "react";

export type UserKind = "administrator" | "employee" | "client" | "partner";
export type User = {
  id: string;
  login: string;
  displayName: string;
  kind: UserKind;
  enabled: boolean;
  roleIds: string[];
};
export type Identity = { user: User; permissions: string[] };
export type Session = Identity & { accessToken: string; expiresAt: string };
export type FieldKind =
  "text" | "integer" | "decimal" | "boolean" | "date" | "select";
export type Visibility = "internal" | "client" | "partner";
export type Scalar = string | number | bigint | boolean | null;
export type FieldDefinition = {
  id?: string;
  name: string;
  kind: FieldKind;
  required: boolean;
  choices: string[];
  visibleTo?: Visibility[];
  templateDefinitionId?: string | null;
};
export type Characteristic = { definition: FieldDefinition; value: Scalar };
export type OrderState =
  "draft" | "active" | "paused" | "completed" | "delivered" | "cancelled";
export type Order = {
  id: string;
  number: string;
  title: string;
  externalStatus: string;
  deadline: string | null;
  deadlineDate: string | null;
  characteristics: Characteristic[];
  state?: OrderState;
  description?: string;
  source?: string;
  archived?: boolean;
  blocked?: boolean;
  overdue?: boolean;
  clientId?: string | null;
  partnerIds?: string[];
  assigneeIds?: string[];
  workflowId?: string | null;
  workflowVersionId?: string | null;
  currentStageId?: string | null;
  createdAt?: string;
  updatedAt?: string;
};
export type ApprovalMode = "none" | "employee" | "client" | "both";
export type Stage = {
  id: string;
  name: string;
  externalStatus: string;
  position: number;
  required: boolean;
  readiness: ("manual" | "materials" | "approvals")[];
  dependsOnPositions: number[];
  approvalMode?: ApprovalMode | null;
};
export type StageState =
  "pending" | "ready" | "in_progress" | "completed" | "skipped";
export type OrderStage = Stage & {
  state: StageState;
  assigneeId: string | null;
  accepted: boolean;
  deadline: string | null;
  deadlineDate: string | null;
  overdue: boolean;
  needsReview: boolean;
};
export type Workflow = {
  id: string;
  name: string;
  archived: boolean;
  stages: Stage[];
};
export type WorkflowVersion = {
  id: string;
  workflowId: string;
  version: number;
  draftRevision: number;
  name: string;
  publishedAt: string;
  publishedBy: string;
  stages: Stage[];
  fieldDefinitions: FieldDefinition[];
};
export type HistoryEvent = {
  id: string;
  actorId: string;
  createdAt: string;
  action: string;
  correlationId: string;
  reason?: string;
  stageId?: string;
  relatedOrderId?: string;
  changes?: Record<string, { before: Scalar; after: Scalar }>;
  stageChanges?: {
    stageId: string;
    stageName: string;
    changes: Record<string, { before: Scalar; after: Scalar }>;
  }[];
};
export type PageData<T> = {
  data: T[];
  totalItems: number | bigint;
  page: number;
  pageSize: number;
};
export type ApiResult<T> = {
  data: T;
  etag: string | null;
  location: string | null;
};

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public requestId?: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}
export function parseApi(text: string): unknown {
  return parse(text, null, {
    parseNumber: (value) => {
      const number = Number(value);
      return isInteger(value) && !Number.isSafeInteger(number)
        ? BigInt(value)
        : number;
    },
  });
}
export function encodeApi(value: unknown): string {
  return stringify(value) ?? "";
}
function messageOf(status: number): string {
  if (status === 401) return "Не удалось подтвердить вход.";
  if (status === 403) return "У вас нет разрешения на эту операцию.";
  if (status === 404) return "Объект не найден или недоступен.";
  if (status === 412)
    return "Данные были изменены. Обновите их перед повторным сохранением.";
  if (status === 409) return "Сейчас операция не может быть выполнена.";
  if (status === 429) return "Слишком много запросов. Попробуйте позже.";
  if (status === 503) return "Сервис сейчас недоступен. Попробуйте позже.";
  return "Не удалось выполнить запрос.";
}
export function isInternal(identity: Identity) {
  return (
    identity.user.kind === "employee" || identity.user.kind === "administrator"
  );
}
export function can(identity: Identity, permission: string, internal = false) {
  return (
    identity.permissions.includes(permission) &&
    (!internal || isInternal(identity))
  );
}
export function isIdentity(value: unknown): value is Identity {
  if (!value || typeof value !== "object") return false;
  const item = value as Partial<Identity>;
  const user = item.user;
  return (
    !!user &&
    typeof user.id === "string" &&
    typeof user.login === "string" &&
    typeof user.displayName === "string" &&
    user.enabled === true &&
    ["administrator", "employee", "client", "partner"].includes(user.kind) &&
    Array.isArray(user.roleIds) &&
    user.roleIds.every((x) => typeof x === "string") &&
    Array.isArray(item.permissions) &&
    item.permissions.every((x) => typeof x === "string")
  );
}
export function isSession(value: unknown): value is Session {
  if (!isIdentity(value)) return false;
  const s = value as Partial<Session>;
  return (
    typeof s.accessToken === "string" &&
    s.accessToken.length > 0 &&
    typeof s.expiresAt === "string" &&
    Number.isFinite(Date.parse(s.expiresAt)) &&
    Date.parse(s.expiresAt) > Date.now()
  );
}
export class ApiClient {
  private retries = new Map<string, string>();
  constructor(
    private token?: string,
    private expired?: () => void,
    private transport: typeof fetch = fetch,
    private actorId?: string,
    private retryStorage?: Pick<Storage, "getItem" | "setItem" | "removeItem">,
  ) {}
  async request<T>(
    path: string,
    options: {
      method?: string;
      body?: unknown;
      etag?: string | null;
      key?: string;
      signal?: AbortSignal;
    } = {},
  ): Promise<ApiResult<T>> {
    if (!path.startsWith("/api/v1/") || path.startsWith("//"))
      throw new Error("Недопустимый адрес API");
    const headers = new Headers({ Accept: "application/json" });
    if (this.token) headers.set("Authorization", `Bearer ${this.token}`);
    if (options.body !== undefined)
      headers.set("Content-Type", "application/json");
    if (options.etag) headers.set("If-Match", options.etag);
    if (options.key) headers.set("Idempotency-Key", options.key);
    const timeout = AbortSignal.timeout(15000);
    const signal = options.signal
      ? AbortSignal.any([options.signal, timeout])
      : timeout;
    let response: Response;
    try {
      response = await this.transport(path, {
        method: options.method ?? "GET",
        body: options.body === undefined ? undefined : encodeApi(options.body),
        headers,
        signal,
        credentials: "omit",
        cache: "no-store",
        redirect: "error",
      });
    } catch (error) {
      if (options.signal?.aborted) throw error;
      throw new ApiError(
        503,
        "NETWORK_UNAVAILABLE",
        "Нет ответа от сервера. Результат записи мог быть не подтверждён.",
      );
    }
    let raw: string;
    try {
      raw = await response.text();
    } catch {
      throw new ApiError(
        503,
        "NETWORK_UNAVAILABLE",
        "Ответ сервера не получен полностью.",
      );
    }
    let data: unknown;
    if (raw && response.headers.get("Content-Type")?.includes("json")) {
      try {
        data = parseApi(raw);
      } catch {
        if (response.ok)
          throw new ApiError(
            503,
            "INVALID_RESPONSE",
            "Сервер вернул некорректный ответ.",
          );
      }
    }
    if (!response.ok) {
      if (response.status === 401 && this.token) this.expired?.();
      const error =
        data && typeof data === "object"
          ? (data as { code?: unknown; message?: unknown; requestId?: unknown })
          : {};
      throw new ApiError(
        response.status,
        typeof error.code === "string" ? error.code : "API_ERROR",
        typeof error.message === "string"
          ? error.message
          : messageOf(response.status),
        typeof error.requestId === "string"
          ? error.requestId
          : (response.headers.get("X-Request-ID") ?? undefined),
      );
    }
    if (response.status !== 204 && data === undefined)
      throw new ApiError(
        503,
        "INVALID_RESPONSE",
        "Сервер не подтвердил операцию корректным ответом.",
      );
    return {
      data: data as T,
      etag: response.headers.get("ETag"),
      location: response.headers.get("Location"),
    };
  }
  get<T>(path: string, signal?: AbortSignal) {
    return this.request<T>(path, { signal });
  }
  async mutate<T>(
    method: string,
    path: string,
    body?: unknown,
    etag?: string | null,
  ): Promise<ApiResult<T>> {
    const fingerprint = encodeApi([method, path, body ?? null, etag ?? null]);
    let storage:
      Pick<Storage, "getItem" | "setItem" | "removeItem"> | undefined;
    let slot: string | undefined;
    let key = this.retries.get(fingerprint);
    let wasRetry = Boolean(key);
    try {
      if (this.actorId) {
        // Only a digest and random operation key are stored, never the token or request body.
        const digest = await crypto.subtle.digest(
          "SHA-256",
          new TextEncoder().encode(encodeApi([this.actorId, fingerprint])),
        );
        slot =
          "da.retry.v1." +
          Array.from(new Uint8Array(digest), (byte) =>
            byte.toString(16).padStart(2, "0"),
          ).join("");
        storage = this.retryStorage ?? window.sessionStorage;
        key = storage.getItem(slot) ?? key;
      }
      wasRetry = Boolean(key);
      key ??= crypto.randomUUID();
      if (storage && slot) storage.setItem(slot, key);
      this.retries.set(fingerprint, key);
    } catch {
      throw new ApiError(
        503,
        "RETRY_STORAGE_UNAVAILABLE",
        "Не удалось сохранить ключ операции. Запрос не отправлен.",
      );
    }
    const clear = () => {
      if (this.retries.get(fingerprint) === key)
        this.retries.delete(fingerprint);
      try {
        if (storage && slot && storage.getItem(slot) === key)
          storage.removeItem(slot);
      } catch {
        // Never turn a confirmed server result into an unknown result.
      }
    };
    try {
      const result = await this.request<T>(path, { method, body, etag, key });
      clear();
      return result;
    } catch (error) {
      // Preserve the key when the server could have committed but the reply was lost.
      if (
        error instanceof ApiError &&
        error.status < 500 &&
        error.status !== 429 &&
        !(wasRetry && [401, 403].includes(error.status)) &&
        !(error.status === 409 && error.code === "REQUEST_IN_PROGRESS")
      )
        clear();
      throw error;
    }
  }
}

export function useRemote<T>(api: ApiClient, path: string | null) {
  const [state, setState] = useState<{
    path: string | null;
    result?: ApiResult<T>;
    error?: unknown;
    loading: boolean;
  }>({ path, loading: !!path });
  const [epoch, setEpoch] = useState(0);
  const reload = useCallback(() => setEpoch((n) => n + 1), []);
  useEffect(() => {
    if (!path) {
      setState({ path, loading: false });
      return;
    }
    const controller = new AbortController();
    setState({ path, loading: true });
    api
      .get<T>(path, controller.signal)
      .then((result) => {
        if (!controller.signal.aborted)
          setState({ path, result, loading: false });
      })
      .catch((error) => {
        if (!controller.signal.aborted)
          setState({ path, error, loading: false });
      });
    return () => controller.abort();
  }, [api, path, epoch]);
  return {
    ...(state.path === path ? state : { path, loading: !!path }),
    reload,
  };
}
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const run = async <T>(fn: () => Promise<T>): Promise<T | undefined> => {
    setBusy(true);
    setError(null);
    try {
      return await fn();
    } catch (e) {
      setError(e);
      return undefined;
    } finally {
      setBusy(false);
    }
  };
  return { busy, error, run, clear: () => setError(null) };
}
