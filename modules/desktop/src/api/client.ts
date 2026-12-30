import type {
  ApiFile,
  AuditItem,
  CommentItem,
  DocumentApprovals,
  DocumentLink,
  DocumentLinkInput,
  FileVersion,
  HistoryItem,
  IntakeItem,
  MaterialSource,
  Order,
  OrderInput,
  OrderPatch,
  OrderStage,
  OrderTransitionAction,
  Page,
  Participant,
  ResourceWithMeta,
  Session,
  StageInput,
  StageTransitionAction,
  UploadSession,
  Visibility,
  Workflow,
  WorkflowVersion
} from '../types';

export class ApiError extends Error {
  status: number;
  code?: string;
  details?: Array<{ field?: string; reason: string }>;
  uploadOffset?: number;

  constructor(
    message: string,
    status: number,
    code?: string,
    details?: Array<{ field?: string; reason: string }>,
    uploadOffset?: number
  ) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.details = details;
    this.uploadOffset = uploadOffset;
  }
}

export interface ListOrdersParams {
  q?: string;
  archived?: boolean;
  stageId?: string;
  sortBy?: 'createdAt' | 'updatedAt' | 'deadline' | 'number' | 'title';
  sortOrder?: 'asc' | 'desc';
  page?: number;
  pageSize?: number;
}

export interface ListAuditParams {
  objectType?: string;
  result?: string;
  page?: number;
  pageSize?: number;
}

function isLocalHostname(hostname: string): boolean {
  const host = hostname.toLowerCase();
  if (host === 'localhost' || host === '127.0.0.1' || host === '::1' || host === '[::1]' || host.endsWith('.local')) {
    return true;
  }
  if (/^10\.\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(host)) return true;
  if (/^192\.168\.\d{1,3}\.\d{1,3}$/.test(host)) return true;
  const m172 = host.match(/^172\.(\d{1,2})\.\d{1,3}\.\d{1,3}$/);
  if (m172) {
    const second = Number(m172[1]);
    if (second >= 16 && second <= 31) return true;
  }
  return false;
}

export function validateServerUrl(raw: string): string {
  const trimmed = raw.trim().replace(/\/+$/, '');
  if (!trimmed) throw new ApiError('Укажите адрес сервера.', 0, 'INVALID_SERVER_URL');
  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    throw new ApiError('Укажите корректный адрес сервера (например, https://server.da.local).', 0, 'INVALID_SERVER_URL');
  }
  if (parsed.protocol === 'https:') return parsed.origin + parsed.pathname.replace(/\/+$/, '');
  if (parsed.protocol === 'http:' && isLocalHostname(parsed.hostname)) {
    return parsed.origin + parsed.pathname.replace(/\/+$/, '');
  }
  if (parsed.protocol === 'http:') {
    throw new ApiError('Для удалённого сервера требуется защищённое соединение HTTPS.', 0, 'INSECURE_SERVER_URL');
  }
  throw new ApiError('Допустимы только протоколы HTTPS (или HTTP в локальной сети).', 0, 'INVALID_SERVER_URL');
}

export class ApiClient {
  private base: string;
  private token: string | null;
  private retryKeys = new Map<string, string>();

  constructor(base: string, token: string | null = null) {
    this.base = base.replace(/\/+$/, '');
    this.token = token;
  }

  getBase(): string {
    return this.base;
  }

  getToken(): string | null {
    return this.token;
  }

  setBase(base: string) {
    this.base = base ? validateServerUrl(base) : '';
    this.retryKeys.clear();
  }

  setToken(token: string | null) {
    this.token = token;
    if (!token) this.retryKeys.clear();
  }

  private shouldPreserveIdempotencyKey(error: unknown): boolean {
    if (!(error instanceof ApiError)) return true;
    return (
      error.status === 0 ||
      error.status >= 500 ||
      error.status === 429 ||
      (error.status === 409 && error.code === 'REQUEST_IN_PROGRESS')
    );
  }

  private async runIdempotent<T>(
    path: string,
    init: RequestInit,
    executor: (finalInit: RequestInit) => Promise<T>,
    explicitKey?: string
  ): Promise<T> {
    const headers = new Headers(init.headers);
    if (explicitKey) {
      headers.set('Idempotency-Key', explicitKey);
      return await executor({ ...init, headers });
    }
    const fingerprint = JSON.stringify([
      (init.method || 'POST').toUpperCase(),
      path,
      typeof init.body === 'string' ? init.body : null,
      headers.get('If-Match') ?? null
    ]);
    let key = this.retryKeys.get(fingerprint);
    if (!key) {
      key = crypto.randomUUID();
      this.retryKeys.set(fingerprint, key);
    }
    headers.set('Idempotency-Key', key);
    try {
      const result = await executor({ ...init, headers });
      this.retryKeys.delete(fingerprint);
      return result;
    } catch (error) {
      if (!this.shouldPreserveIdempotencyKey(error)) {
        this.retryKeys.delete(fingerprint);
      }
      throw error;
    }
  }

  private idempotentRequest<T>(path: string, init: RequestInit, explicitKey?: string, timeoutMs = 30000): Promise<T> {
    return this.runIdempotent(path, init, (finalInit) => this.request<T>(path, finalInit, true, timeoutMs), explicitKey);
  }

  private idempotentRequestWithMeta<T>(
    path: string,
    init: RequestInit,
    explicitKey?: string
  ): Promise<ResourceWithMeta<T>> {
    return this.runIdempotent(path, init, (finalInit) => this.requestWithMeta<T>(path, finalInit), explicitKey);
  }

  getDownloadUrl(fileId: string, versionId: string): string {
    const base = validateServerUrl(this.base);
    return `${base}/api/v1/files/${encodeURIComponent(fileId)}/versions/${encodeURIComponent(versionId)}/download`;
  }

  private async rawRequest(
    path: string,
    init: RequestInit = {},
    includeAuth = true,
    timeoutMs = 30000
  ): Promise<{ status: number; headers: Headers; text: () => Promise<string>; json: () => Promise<unknown>; blob: () => Promise<Blob> }> {
    const base = validateServerUrl(this.base);
    const headers = new Headers(init.headers);
    if (!headers.has('Accept')) headers.set('Accept', 'application/json');
    if (init.body && !(init.body instanceof Blob) && !(init.body instanceof Uint8Array) && !(init.body instanceof ArrayBuffer) && !headers.has('Content-Type')) {
      headers.set('Content-Type', 'application/json');
    }
    if (includeAuth && this.token) headers.set('Authorization', `Bearer ${this.token}`);

    if (typeof window !== 'undefined' && window.daDesktop?.apiRequest) {
      const requestId = crypto.randomUUID();
      const headerObj: Record<string, string> = {};
      headers.forEach((value, key) => {
        headerObj[key] = value;
      });
      const onExternalAbort = () => {
        void window.daDesktop?.apiAbort(requestId);
      };
      if (init.signal) {
        if (init.signal.aborted) {
          throw new ApiError('Передача приостановлена или отменена.', 0, 'ABORTED');
        }
        init.signal.addEventListener('abort', onExternalAbort, { once: true });
      }
      let bodyText: string | undefined;
      let bodyBytes: Uint8Array | undefined;
      if (typeof init.body === 'string') {
        bodyText = init.body;
      } else if (init.body instanceof Uint8Array) {
        bodyBytes = init.body;
      } else if (init.body instanceof ArrayBuffer) {
        bodyBytes = new Uint8Array(init.body);
      } else if (init.body instanceof Blob) {
        bodyBytes = new Uint8Array(await init.body.arrayBuffer());
      }
      let ipcRes: { status: number; headers: Record<string, string>; bodyText: string };
      try {
        ipcRes = await window.daDesktop.apiRequest({
          requestId,
          url: `${base}${path}`,
          method: init.method || 'GET',
          headers: headerObj,
          bodyText,
          bodyBytes,
          timeoutMs
        });
      } catch (error) {
        const name = error instanceof Error ? error.name : '';
        const msg = error instanceof Error ? error.message : '';
        if (name === 'TimeoutError' || msg.includes('время ожидания')) {
          throw new ApiError('Превышено время ожидания ответа сервера.', 0, 'TIMEOUT');
        }
        if (init.signal?.aborted || name === 'AbortError' || msg.includes('приостановлена или отменена')) {
          throw new ApiError('Передача приостановлена или отменена.', 0, 'ABORTED');
        }
        throw new ApiError('Не удалось подключиться к API. Проверьте адрес сервера и состояние службы.', 0, 'NETWORK_ERROR');
      } finally {
        if (init.signal) init.signal.removeEventListener('abort', onExternalAbort);
      }
      const resHeaders = new Headers(ipcRes.headers);
      if (ipcRes.status < 200 || ipcRes.status >= 300) {
        let data: { message?: string; code?: string; details?: Array<{ field?: string; reason: string }>; offset?: number } = {};
        try {
          data = JSON.parse(ipcRes.bodyText || '{}');
        } catch {}
        const offsetHeader = resHeaders.get('Upload-Offset');
        const parsedOffset = offsetHeader !== null ? Number(offsetHeader) : data.offset;
        throw new ApiError(
          data.message || `Ошибка API: HTTP ${ipcRes.status}`,
          ipcRes.status,
          data.code,
          data.details,
          Number.isFinite(parsedOffset) ? parsedOffset : undefined
        );
      }
      return {
        status: ipcRes.status,
        headers: resHeaders,
        text: async () => ipcRes.bodyText,
        json: async () => JSON.parse(ipcRes.bodyText || 'null'),
        blob: async () => new Blob([ipcRes.bodyText])
      };
    }

    const timeoutController = new AbortController();
    let timedOut = false;
    const onExternalAbort = () => timeoutController.abort();
    if (init.signal) {
      if (init.signal.aborted) {
        throw new ApiError('Передача приостановлена или отменена.', 0, 'ABORTED');
      }
      init.signal.addEventListener('abort', onExternalAbort, { once: true });
    }
    const timer = globalThis.setTimeout(() => {
      timedOut = true;
      timeoutController.abort();
    }, timeoutMs);
    let response: Response;
    try {
      response = await fetch(`${base}${path}`, {
        ...init,
        headers,
        redirect: 'error',
        signal: timeoutController.signal
      });
    } catch (error) {
      if (timedOut) {
        throw new ApiError('Превышено время ожидания ответа сервера.', 0, 'TIMEOUT');
      }
      if (init.signal?.aborted || (error instanceof DOMException && error.name === 'AbortError')) {
        throw new ApiError('Передача приостановлена или отменена.', 0, 'ABORTED');
      }
      throw new ApiError('Не удалось подключиться к API. Проверьте адрес сервера и состояние службы.', 0, 'NETWORK_ERROR');
    } finally {
      globalThis.clearTimeout(timer);
      if (init.signal) init.signal.removeEventListener('abort', onExternalAbort);
    }
    if (!response.ok) {
      let data: { message?: string; code?: string; details?: Array<{ field?: string; reason: string }>; offset?: number } = {};
      try {
        data = await response.json();
      } catch {}
      const offsetHeader = response.headers.get('Upload-Offset');
      const parsedOffset = offsetHeader !== null ? Number(offsetHeader) : data.offset;
      throw new ApiError(
        data.message || `Ошибка API: HTTP ${response.status}`,
        response.status,
        data.code,
        data.details,
        Number.isFinite(parsedOffset) ? parsedOffset : undefined
      );
    }
    return response;
  }

  async request<T>(path: string, init: RequestInit = {}, includeAuth = true, timeoutMs = 30000): Promise<T> {
    const response = await this.rawRequest(path, init, includeAuth, timeoutMs);
    if (response.status === 204) return undefined as T;
    return (await response.json()) as T;
  }

  async requestWithMeta<T>(path: string, init: RequestInit = {}): Promise<ResourceWithMeta<T>> {
    const response = await this.rawRequest(path, init, true, 30000);
    const data = response.status === 204 ? (undefined as T) : ((await response.json()) as T);
    return { data, etag: response.headers.get('ETag') };
  }

  async health(overrideBase?: string): Promise<{ status: 'ok' }> {
    const targetBase = validateServerUrl(overrideBase ?? this.base);
    if (typeof window !== 'undefined' && window.daDesktop?.apiRequest) {
      let ipcRes: { status: number; headers: Record<string, string>; bodyText: string };
      try {
        ipcRes = await window.daDesktop.apiRequest({
          requestId: crypto.randomUUID(),
          url: `${targetBase}/health`,
          method: 'GET',
          headers: { Accept: 'application/json' },
          timeoutMs: 15000
        });
      } catch (error) {
        const msg = error instanceof Error ? error.message : '';
        if (msg.includes('время ожидания')) {
          throw new ApiError('Превышено время ожидания ответа сервера.', 0, 'TIMEOUT');
        }
        throw new ApiError('Не удалось подключиться к API. Проверьте адрес сервера и состояние службы.', 0, 'NETWORK_ERROR');
      }
      if (ipcRes.status < 200 || ipcRes.status >= 300) {
        throw new ApiError(`Ошибка API: HTTP ${ipcRes.status}`, ipcRes.status);
      }
      return JSON.parse(ipcRes.bodyText || '{"status":"ok"}') as { status: 'ok' };
    }
    const controller = new AbortController();
    let timedOut = false;
    const timer = globalThis.setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, 15000);
    let response: Response;
    try {
      response = await fetch(`${targetBase}/health`, {
        headers: { Accept: 'application/json' },
        redirect: 'error',
        signal: controller.signal
      });
    } catch {
      if (timedOut) {
        throw new ApiError('Превышено время ожидания ответа сервера.', 0, 'TIMEOUT');
      }
      throw new ApiError('Не удалось подключиться к API. Проверьте адрес сервера и состояние службы.', 0, 'NETWORK_ERROR');
    } finally {
      globalThis.clearTimeout(timer);
    }
    if (!response.ok) {
      throw new ApiError(`Ошибка API: HTTP ${response.status}`, response.status);
    }
    return (await response.json()) as { status: 'ok' };
  }

  login(login: string, password: string) {
    return this.request<Session>(
      '/api/v1/auth/login',
      {
        method: 'POST',
        body: JSON.stringify({ login, password })
      },
      false
    );
  }

  me() {
    return this.request<{ user: Session['user']; permissions: string[] }>('/api/v1/auth/me');
  }

  logout() {
    return this.request<void>('/api/v1/auth/logout', { method: 'POST' });
  }

  listOrders(params: ListOrdersParams = {}) {
    const search = new URLSearchParams({
      page: String(params.page ?? 1),
      pageSize: String(params.pageSize ?? 20),
      sortBy: params.sortBy ?? 'createdAt',
      sortOrder: params.sortOrder ?? 'desc'
    });
    if (params.q) search.set('q', params.q);
    if (params.archived !== undefined) search.set('archived', String(params.archived));
    if (params.stageId) search.set('stageId', params.stageId);
    return this.request<Page<Order>>(`/api/v1/orders?${search}`);
  }

  getOrder(id: string) {
    return this.requestWithMeta<Order>(`/api/v1/orders/${encodeURIComponent(id)}`);
  }

  createOrder(input: OrderInput, idempotencyKey?: string) {
    return this.idempotentRequestWithMeta<Order>(
      '/api/v1/orders',
      {
        method: 'POST',
        body: JSON.stringify(input)
      },
      idempotencyKey
    );
  }

  updateOrder(id: string, patch: OrderPatch, etag: string) {
    return this.idempotentRequestWithMeta<Order>(`/api/v1/orders/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      headers: { 'If-Match': etag },
      body: JSON.stringify(patch)
    });
  }

  archiveOrder(id: string, etag: string) {
    return this.idempotentRequestWithMeta<Order>(`/api/v1/orders/${encodeURIComponent(id)}/archive`, {
      method: 'POST',
      headers: { 'If-Match': etag }
    });
  }

  transitionOrder(id: string, input: { action: OrderTransitionAction; reason?: string; stageId?: string }, etag: string) {
    return this.idempotentRequestWithMeta<Order>(`/api/v1/orders/${encodeURIComponent(id)}/transitions`, {
      method: 'POST',
      headers: { 'If-Match': etag },
      body: JSON.stringify(input)
    });
  }

  applyWorkflowVersion(orderId: string, workflowId: string, versionId: string, etag: string) {
    return this.idempotentRequestWithMeta<Order>(`/api/v1/orders/${encodeURIComponent(orderId)}/workflow`, {
      method: 'PUT',
      headers: { 'If-Match': etag },
      body: JSON.stringify({ workflowId, versionId })
    });
  }

  listOrderStages(id: string) {
    return this.requestWithMeta<Page<OrderStage>>(`/api/v1/orders/${encodeURIComponent(id)}/stages?page=1&pageSize=100`);
  }

  replaceOrderStages(id: string, stages: StageInput[], etag: string) {
    return this.idempotentRequestWithMeta<OrderStage[]>(`/api/v1/orders/${encodeURIComponent(id)}/stages`, {
      method: 'PUT',
      headers: { 'If-Match': etag },
      body: JSON.stringify(stages)
    });
  }

  transitionStage(
    orderId: string,
    stageId: string,
    input: { action: StageTransitionAction; reason?: string },
    etag: string
  ) {
    return this.idempotentRequestWithMeta<OrderStage>(
      `/api/v1/orders/${encodeURIComponent(orderId)}/stages/${encodeURIComponent(stageId)}/transitions`,
      {
        method: 'POST',
        headers: { 'If-Match': etag },
        body: JSON.stringify(input)
      }
    );
  }

  assignStage(orderId: string, stageId: string, userId: string, etag: string) {
    return this.idempotentRequestWithMeta<OrderStage>(
      `/api/v1/orders/${encodeURIComponent(orderId)}/stages/${encodeURIComponent(stageId)}/assignment`,
      {
        method: 'PUT',
        headers: { 'If-Match': etag },
        body: JSON.stringify({ userId })
      }
    );
  }

  stageAssignmentAction(
    orderId: string,
    stageId: string,
    action: 'accept' | 'refuse',
    etag: string,
    reason?: string
  ) {
    return this.idempotentRequestWithMeta<OrderStage>(
      `/api/v1/orders/${encodeURIComponent(orderId)}/stages/${encodeURIComponent(stageId)}/assignment/actions`,
      {
        method: 'POST',
        headers: { 'If-Match': etag },
        body: JSON.stringify(reason ? { action, reason } : { action })
      }
    );
  }

  listOrderComments(id: string) {
    return this.request<Page<CommentItem>>(`/api/v1/orders/${encodeURIComponent(id)}/comments?page=1&pageSize=100`);
  }

  listOrderDocuments(orderId: string) {
    return this.request<Page<DocumentLink>>(`/api/v1/orders/${encodeURIComponent(orderId)}/documents?page=1&pageSize=100`);
  }

  createOrderDocument(orderId: string, input: DocumentLinkInput, idempotencyKey?: string) {
    return this.idempotentRequestWithMeta<DocumentLink>(
      `/api/v1/orders/${encodeURIComponent(orderId)}/documents`,
      {
        method: 'POST',
        body: JSON.stringify(input)
      },
      idempotencyKey
    );
  }

  reconcileOrderDocument(orderId: string, linkId: string) {
    return this.requestWithMeta<DocumentLink>(
      `/api/v1/orders/${encodeURIComponent(orderId)}/documents/${encodeURIComponent(linkId)}/reconcile`,
      { method: 'POST' }
    );
  }

  listDocumentApprovals(orderId: string, linkId: string) {
    return this.request<DocumentApprovals>(
      `/api/v1/orders/${encodeURIComponent(orderId)}/documents/${encodeURIComponent(linkId)}/approvals`
    );
  }

  approveDocumentVersion(
    orderId: string,
    linkId: string,
    input: { versionId: string; decision: 'approved' | 'rejected'; reason?: string | null },
    etag: string,
    idempotencyKey?: string
  ) {
    return this.idempotentRequestWithMeta<DocumentLink>(
      `/api/v1/orders/${encodeURIComponent(orderId)}/documents/${encodeURIComponent(linkId)}/approvals`,
      {
        method: 'POST',
        headers: { 'If-Match': etag },
        body: JSON.stringify(input)
      },
      idempotencyKey
    );
  }

  createComment(id: string, text: string, visibility: Visibility) {
    return this.idempotentRequest<CommentItem>(`/api/v1/orders/${encodeURIComponent(id)}/comments`, {
      method: 'POST',
      body: JSON.stringify({ text, visibility })
    });
  }

  listOrderHistory(id: string) {
    return this.request<Page<HistoryItem>>(`/api/v1/orders/${encodeURIComponent(id)}/history?page=1&pageSize=100`);
  }

  listOrderParticipants(id: string) {
    return this.requestWithMeta<Page<Participant>>(`/api/v1/orders/${encodeURIComponent(id)}/participants?page=1&pageSize=100`);
  }

  replaceOrderParticipants(id: string, participants: Participant[], etag: string) {
    return this.idempotentRequestWithMeta<Participant[]>(`/api/v1/orders/${encodeURIComponent(id)}/participants`, {
      method: 'PUT',
      headers: { 'If-Match': etag },
      body: JSON.stringify(participants)
    });
  }

  listWorkflows() {
    return this.request<Page<Workflow>>('/api/v1/workflows?page=1&pageSize=100');
  }

  getWorkflow(id: string) {
    return this.requestWithMeta<Workflow>(`/api/v1/workflows/${encodeURIComponent(id)}`);
  }

  createWorkflow(name: string, stages: StageInput[]) {
    return this.idempotentRequestWithMeta<Workflow>('/api/v1/workflows', {
      method: 'POST',
      body: JSON.stringify({ name, stages })
    });
  }

  updateWorkflow(id: string, patch: { name?: string; stages?: StageInput[] }, etag: string) {
    return this.idempotentRequestWithMeta<Workflow>(`/api/v1/workflows/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      headers: { 'If-Match': etag },
      body: JSON.stringify(patch)
    });
  }

  publishWorkflow(id: string, etag: string) {
    return this.idempotentRequestWithMeta<WorkflowVersion>(`/api/v1/workflows/${encodeURIComponent(id)}/publish`, {
      method: 'POST',
      headers: { 'If-Match': etag }
    });
  }

  listWorkflowVersions(id: string) {
    return this.request<Page<WorkflowVersion>>(`/api/v1/workflows/${encodeURIComponent(id)}/versions?page=1&pageSize=100`);
  }

  archiveWorkflow(id: string, etag: string) {
    return this.idempotentRequestWithMeta<Workflow>(`/api/v1/workflows/${encodeURIComponent(id)}/archive`, {
      method: 'POST',
      headers: { 'If-Match': etag }
    });
  }

  createUpload(
    input: {
      name: string;
      mediaType?: string;
      size: number;
      sha256: string;
      orderId: string | null;
      fileId: string | null;
      visibility: Visibility;
      source: MaterialSource;
    },
    idempotencyKey?: string,
    signal?: AbortSignal
  ) {
    return this.idempotentRequest<UploadSession>(
      '/api/v1/uploads',
      {
        method: 'POST',
        body: JSON.stringify(input),
        signal
      },
      idempotencyKey
    );
  }

  getUpload(id: string, signal?: AbortSignal) {
    return this.request<UploadSession>(`/api/v1/uploads/${encodeURIComponent(id)}`, { signal });
  }

  appendUploadChunk(id: string, offset: number, chunk: Uint8Array | Blob, signal?: AbortSignal) {
    const body: BodyInit = chunk instanceof Blob ? chunk : new Uint8Array(chunk);
    return this.request<UploadSession>(
      `/api/v1/uploads/${encodeURIComponent(id)}`,
      {
        method: 'PATCH',
        headers: {
          'Content-Type': 'application/octet-stream',
          'Upload-Offset': String(offset)
        },
        body,
        signal
      },
      true,
      120000
    );
  }

  completeUpload(id: string, idempotencyKey?: string, signal?: AbortSignal) {
    return this.idempotentRequest<UploadSession>(
      `/api/v1/uploads/${encodeURIComponent(id)}/complete`,
      {
        method: 'POST',
        signal
      },
      idempotencyKey
    );
  }

  cancelUpload(id: string) {
    return this.request<void>(`/api/v1/uploads/${encodeURIComponent(id)}`, { method: 'DELETE' });
  }

  listFiles(params: { orderId?: string; deleted?: boolean; page?: number; pageSize?: number } = {}) {
    const search = new URLSearchParams({
      page: String(params.page ?? 1),
      pageSize: String(params.pageSize ?? 100)
    });
    if (params.orderId) search.set('orderId', params.orderId);
    if (params.deleted !== undefined) search.set('deleted', String(params.deleted));
    return this.request<Page<ApiFile>>(`/api/v1/files?${search}`);
  }

  getFile(id: string) {
    return this.requestWithMeta<ApiFile>(`/api/v1/files/${encodeURIComponent(id)}`);
  }

  deleteFile(id: string, etag: string) {
    return this.request<void>(`/api/v1/files/${encodeURIComponent(id)}`, {
      method: 'DELETE',
      headers: { 'If-Match': etag }
    });
  }

  restoreFile(id: string, etag: string) {
    return this.idempotentRequestWithMeta<ApiFile>(`/api/v1/files/${encodeURIComponent(id)}/restore`, {
      method: 'POST',
      headers: { 'If-Match': etag }
    });
  }

  listFileVersions(id: string) {
    return this.request<Page<FileVersion>>(`/api/v1/files/${encodeURIComponent(id)}/versions?page=1&pageSize=100`);
  }

  restoreFileVersion(fileId: string, versionId: string, etag: string) {
    return this.idempotentRequestWithMeta<FileVersion>(
      `/api/v1/files/${encodeURIComponent(fileId)}/versions/${encodeURIComponent(versionId)}/restore`,
      {
        method: 'POST',
        headers: { 'If-Match': etag }
      }
    );
  }

  async downloadFileVersionBlob(fileId: string, versionId: string): Promise<Blob> {
    const response = await this.rawRequest(
      `/api/v1/files/${encodeURIComponent(fileId)}/versions/${encodeURIComponent(versionId)}/download`,
      { headers: { Accept: 'application/octet-stream' } }
    );
    return await response.blob();
  }

  listIncoming(params: { assigned?: boolean; page?: number; pageSize?: number } = {}) {
    const search = new URLSearchParams({
      page: String(params.page ?? 1),
      pageSize: String(params.pageSize ?? 100)
    });
    if (params.assigned !== undefined) search.set('assigned', String(params.assigned));
    return this.request<Page<IntakeItem>>(`/api/v1/intake?${search}`);
  }

  getIncoming(id: string) {
    return this.requestWithMeta<IntakeItem>(`/api/v1/intake/${encodeURIComponent(id)}`);
  }

  assignIncoming(id: string, orderId: string, etag: string) {
    return this.requestWithMeta<IntakeItem>(`/api/v1/intake/${encodeURIComponent(id)}/assignment`, {
      method: 'PUT',
      headers: { 'If-Match': etag },
      body: JSON.stringify({ orderId })
    });
  }

  listAudit(params: ListAuditParams = {}) {
    const search = new URLSearchParams({
      page: String(params.page ?? 1),
      pageSize: String(params.pageSize ?? 50)
    });
    if (params.objectType) search.set('objectType', params.objectType);
    if (params.result) search.set('result', params.result);
    return this.request<Page<AuditItem>>(`/api/v1/audit?${search}`);
  }
}
