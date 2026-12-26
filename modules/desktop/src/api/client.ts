import type {
  ApiFile,
  AuditItem,
  CommentItem,
  FileVersion,
  HistoryItem,
  IntakeItem,
  MaterialSource,
  Order,
  OrderInput,
  OrderPatch,
  Page,
  Participant,
  ResourceWithMeta,
  Session,
  StageInput,
  UploadSession,
  Visibility,
  Workflow,
  WorkflowStage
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

export class ApiClient {
  private base: string;
  private token: string | null;

  constructor(base: string, token: string | null = null) {
    this.base = base.replace(/\/+$/, '');
    this.token = token;
  }

  getBase(): string {
    return this.base;
  }

  setBase(base: string) {
    this.base = base.replace(/\/+$/, '');
  }

  setToken(token: string | null) {
    this.token = token;
  }

  private async rawRequest(path: string, init: RequestInit = {}): Promise<Response> {
    const headers = new Headers(init.headers);
    if (!headers.has('Accept')) headers.set('Accept', 'application/json');
    if (init.body && !(init.body instanceof Blob) && !(init.body instanceof Uint8Array) && !(init.body instanceof ArrayBuffer) && !headers.has('Content-Type')) {
      headers.set('Content-Type', 'application/json');
    }
    if (this.token) headers.set('Authorization', `Bearer ${this.token}`);
    let response: Response;
    try {
      response = await fetch(`${this.base}${path}`, { ...init, headers });
    } catch {
      throw new ApiError('Не удалось подключиться к API. Проверьте адрес сервера и состояние службы.', 0, 'NETWORK_ERROR');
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

  async request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const response = await this.rawRequest(path, init);
    if (response.status === 204) return undefined as T;
    return (await response.json()) as T;
  }

  async requestWithMeta<T>(path: string, init: RequestInit = {}): Promise<ResourceWithMeta<T>> {
    const response = await this.rawRequest(path, init);
    const data = response.status === 204 ? (undefined as T) : ((await response.json()) as T);
    return { data, etag: response.headers.get('ETag') };
  }

  health() {
    return this.request<{ status: 'ok' }>('/health');
  }

  login(login: string, password: string) {
    return this.request<Session>('/api/v1/auth/login', {
      method: 'POST',
      body: JSON.stringify({ login, password })
    });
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

  createOrder(input: OrderInput) {
    return this.requestWithMeta<Order>('/api/v1/orders', {
      method: 'POST',
      headers: { 'Idempotency-Key': crypto.randomUUID() },
      body: JSON.stringify(input)
    });
  }

  updateOrder(id: string, patch: OrderPatch, etag: string) {
    return this.requestWithMeta<Order>(`/api/v1/orders/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      headers: { 'If-Match': etag },
      body: JSON.stringify(patch)
    });
  }

  archiveOrder(id: string, etag: string) {
    return this.requestWithMeta<Order>(`/api/v1/orders/${encodeURIComponent(id)}/archive`, {
      method: 'POST',
      headers: { 'Idempotency-Key': crypto.randomUUID(), 'If-Match': etag }
    });
  }

  listOrderStages(id: string) {
    return this.requestWithMeta<Page<WorkflowStage>>(`/api/v1/orders/${encodeURIComponent(id)}/stages?page=1&pageSize=100`);
  }

  replaceOrderStages(id: string, stages: StageInput[], etag: string) {
    return this.requestWithMeta<WorkflowStage[]>(`/api/v1/orders/${encodeURIComponent(id)}/stages`, {
      method: 'PUT',
      headers: { 'If-Match': etag },
      body: JSON.stringify(stages)
    });
  }

  changeOrderStage(id: string, stageId: string, etag: string) {
    return this.requestWithMeta<Order>(`/api/v1/orders/${encodeURIComponent(id)}/stage`, {
      method: 'POST',
      headers: { 'Idempotency-Key': crypto.randomUUID(), 'If-Match': etag },
      body: JSON.stringify({ stageId })
    });
  }

  listOrderComments(id: string) {
    return this.request<Page<CommentItem>>(`/api/v1/orders/${encodeURIComponent(id)}/comments?page=1&pageSize=100`);
  }

  createComment(id: string, text: string, visibility: Visibility) {
    return this.request<CommentItem>(`/api/v1/orders/${encodeURIComponent(id)}/comments`, {
      method: 'POST',
      headers: { 'Idempotency-Key': crypto.randomUUID() },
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
    return this.requestWithMeta<Participant[]>(`/api/v1/orders/${encodeURIComponent(id)}/participants`, {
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
    return this.requestWithMeta<Workflow>('/api/v1/workflows', {
      method: 'POST',
      headers: { 'Idempotency-Key': crypto.randomUUID() },
      body: JSON.stringify({ name, stages })
    });
  }

  updateWorkflow(id: string, patch: { name?: string; stages?: StageInput[] }, etag: string) {
    return this.requestWithMeta<Workflow>(`/api/v1/workflows/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      headers: { 'If-Match': etag },
      body: JSON.stringify(patch)
    });
  }

  archiveWorkflow(id: string, etag: string) {
    return this.requestWithMeta<Workflow>(`/api/v1/workflows/${encodeURIComponent(id)}/archive`, {
      method: 'POST',
      headers: { 'Idempotency-Key': crypto.randomUUID(), 'If-Match': etag }
    });
  }

  createUpload(input: {
    name: string;
    mediaType?: string;
    size: number;
    sha256: string;
    orderId: string | null;
    fileId: string | null;
    visibility: Visibility;
    source: MaterialSource;
  }) {
    return this.request<UploadSession>('/api/v1/uploads', {
      method: 'POST',
      headers: { 'Idempotency-Key': crypto.randomUUID() },
      body: JSON.stringify(input)
    });
  }

  getUpload(id: string) {
    return this.request<UploadSession>(`/api/v1/uploads/${encodeURIComponent(id)}`);
  }

  appendUploadChunk(id: string, offset: number, chunk: Uint8Array | Blob) {
    const body: BodyInit = chunk instanceof Blob ? chunk : new Uint8Array(chunk);
    return this.request<UploadSession>(`/api/v1/uploads/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      headers: {
        'Content-Type': 'application/octet-stream',
        'Upload-Offset': String(offset)
      },
      body
    });
  }

  completeUpload(id: string) {
    return this.request<UploadSession>(`/api/v1/uploads/${encodeURIComponent(id)}/complete`, {
      method: 'POST',
      headers: { 'Idempotency-Key': crypto.randomUUID() }
    });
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
    return this.requestWithMeta<ApiFile>(`/api/v1/files/${encodeURIComponent(id)}/restore`, {
      method: 'POST',
      headers: { 'Idempotency-Key': crypto.randomUUID(), 'If-Match': etag }
    });
  }

  listFileVersions(id: string) {
    return this.request<Page<FileVersion>>(`/api/v1/files/${encodeURIComponent(id)}/versions?page=1&pageSize=100`);
  }

  restoreFileVersion(fileId: string, versionId: string, etag: string) {
    return this.requestWithMeta<FileVersion>(
      `/api/v1/files/${encodeURIComponent(fileId)}/versions/${encodeURIComponent(versionId)}/restore`,
      {
        method: 'POST',
        headers: { 'Idempotency-Key': crypto.randomUUID(), 'If-Match': etag }
      }
    );
  }

  async downloadFileVersion(fileId: string, versionId: string): Promise<Uint8Array> {
    const response = await this.rawRequest(
      `/api/v1/files/${encodeURIComponent(fileId)}/versions/${encodeURIComponent(versionId)}/download`,
      { headers: { Accept: 'application/octet-stream' } }
    );
    return new Uint8Array(await response.arrayBuffer());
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
