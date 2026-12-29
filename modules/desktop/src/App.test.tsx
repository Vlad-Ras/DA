import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import App from './App';

const user = {
  id: '00000000-0000-4000-8000-000000000001',
  login: 'employee',
  displayName: 'Сотрудник производства',
  roleIds: [],
  enabled: true,
  kind: 'employee'
};

const fullPermissions = [
  'orders.read',
  'orders.write',
  'orders.archive',
  'orders.lifecycle.manage',
  'orders.stages.manage',
  'orders.stages.execute',
  'workflows.read',
  'workflows.write',
  'comments.read',
  'comments.write',
  'orders.history.read',
  'orders.participants.manage',
  'orders.internal.read',
  'files.read',
  'files.upload',
  'files.manage',
  'orders.documents.read',
  'orders.documents.manage',
  'orders.documents.approve',
  'intake.read',
  'intake.manage',
  'audit.read'
];

const orderStages = [
  {
    id: '00000000-0000-4000-8000-000000000011',
    name: 'Приём макета',
    externalStatus: 'В работе',
    position: 0,
    required: true,
    readiness: ['manual'],
    dependsOnPositions: [],
    state: 'in_progress',
    assigneeId: null,
    accepted: true,
    deadline: null,
    deadlineDate: null,
    overdue: false,
    needsReview: false
  },
  {
    id: '00000000-0000-4000-8000-000000000012',
    name: 'Печать',
    externalStatus: 'В печати',
    position: 1,
    required: true,
    readiness: ['manual'],
    dependsOnPositions: [0],
    state: 'ready',
    assigneeId: null,
    accepted: false,
    deadline: null,
    deadlineDate: null,
    overdue: false,
    needsReview: false
  }
];

const workflow = {
  id: '00000000-0000-4000-8000-000000000010',
  name: 'Основной процесс',
  archived: false,
  stages: orderStages
};

const order = {
  id: '00000000-0000-4000-8000-000000000099',
  number: 'DA-2026-001',
  title: 'Баннер 3x2 м',
  clientId: '00000000-0000-4000-8000-000000000020',
  partnerIds: [],
  assigneeIds: [],
  deadline: null,
  deadlineDate: null,
  workflowId: workflow.id,
  workflowVersionId: '00000000-0000-4000-8000-000000000030',
  createdAt: '2026-12-25T10:00:00.000Z',
  updatedAt: '2026-12-25T10:00:00.000Z',
  archived: false,
  externalStatus: 'В работе',
  currentStageId: orderStages[0].id,
  state: 'active' as const,
  blocked: false,
  overdue: false
};

const archivedOrder = {
  ...order,
  id: '00000000-0000-4000-8000-000000000100',
  number: 'DA-2026-000',
  title: 'Архивные визитки',
  archived: true
};

function stubApi(perms: string[] = fullPermissions) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method || 'GET';
      if (url.endsWith('/health')) return new Response(JSON.stringify({ status: 'ok' }), { status: 200 });
      if (url.endsWith('/api/v1/auth/login')) {
        return new Response(
          JSON.stringify({ accessToken: 'session-token', expiresAt: '2026-12-26T00:00:00.000Z', user, permissions: perms }),
          { status: 200 }
        );
      }
      if (url.endsWith('/api/v1/workflows?page=1&pageSize=100')) {
        return new Response(JSON.stringify({ data: [workflow], totalItems: 1, page: 1, pageSize: 100 }), { status: 200 });
      }
      if (url.includes(`/api/v1/workflows/${workflow.id}/versions`)) {
        return new Response(
          JSON.stringify({
            data: [{ id: '00000000-0000-4000-8000-000000000030', workflowId: workflow.id, version: 1, draftRevision: 1, name: workflow.name, publishedAt: '2026-12-25T09:00:00.000Z', publishedBy: user.id, stages: orderStages }],
            totalItems: 1,
            page: 1,
            pageSize: 100
          }),
          { status: 200 }
        );
      }
      if (url.includes('/api/v1/orders?') && url.includes('archived=true')) {
        return new Response(JSON.stringify({ data: [archivedOrder], totalItems: 1, page: 1, pageSize: 20 }), { status: 200 });
      }
      if (url.includes('/api/v1/orders?')) {
        return new Response(JSON.stringify({ data: [order], totalItems: 1, page: 1, pageSize: 20 }), { status: 200 });
      }
      if (url.endsWith(`/api/v1/orders/${order.id}`) && method === 'GET') {
        return new Response(JSON.stringify(order), { status: 200, headers: { ETag: '"etag-1"' } });
      }
      if (url.endsWith(`/api/v1/orders/${order.id}/stages?page=1&pageSize=100`)) {
        return new Response(JSON.stringify({ data: orderStages, totalItems: 2, page: 1, pageSize: 100 }), {
          status: 200,
          headers: { ETag: '"st-1"' }
        });
      }
      if (url.endsWith(`/api/v1/orders/${order.id}/stages/${orderStages[1].id}/transitions`) && method === 'POST') {
        return new Response(JSON.stringify({ ...orderStages[1], state: 'in_progress' }), {
          status: 200,
          headers: { ETag: '"etag-2"' }
        });
      }
      if (url.endsWith(`/api/v1/orders/${order.id}/transitions`) && method === 'POST') {
        return new Response(JSON.stringify({ ...order, state: 'paused' }), {
          status: 200,
          headers: { ETag: '"etag-3"' }
        });
      }
      if (url.endsWith(`/api/v1/orders/${order.id}/comments`) && method === 'POST') {
        return new Response(
          JSON.stringify({
            id: '00000000-0000-4000-8000-000000000201',
            text: 'Проверено',
            visibility: 'internal',
            authorId: user.id,
            createdAt: '2026-12-25T10:10:00.000Z'
          }),
          { status: 201 }
        );
      }
      if (url.endsWith('/api/v1/orders') && method === 'POST') {
        return new Response(JSON.stringify({ ...order, number: 'DA-2026-002', title: 'Визитки', state: 'draft' }), {
          status: 201,
          headers: { ETag: '"etag-new"' }
        });
      }
      if (url.endsWith(`/api/v1/orders/${order.id}/workflow`) && method === 'PUT') {
        return new Response(JSON.stringify({ ...order, number: 'DA-2026-002', title: 'Визитки', state: 'draft' }), {
          status: 200,
          headers: { ETag: '"etag-wf"' }
        });
      }
      return new Response(JSON.stringify({ data: [], totalItems: 0, page: 1, pageSize: 100 }), { status: 200 });
    })
  );
}

function submitLogin() {
  fireEvent.change(screen.getByLabelText('Адрес сервера *'), { target: { value: 'https://api.da.local' } });
  fireEvent.change(screen.getByLabelText('Логин *'), { target: { value: 'employee' } });
  fireEvent.change(screen.getByLabelText('Пароль *'), { target: { value: 'secret-pass' } });
  fireEvent.click(screen.getByRole('button', { name: 'Войти' }));
}

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe('DA Desktop — Модуль C', () => {
  it('показывает ошибки валидации рядом с полями при пустом входе', () => {
    stubApi();
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'Войти' }));
    expect(screen.getByText('Укажите адрес сервера.')).toBeInTheDocument();
    expect(screen.getByText('Введите имя учётной записи.')).toBeInTheDocument();
    expect(screen.getByText('Введите пароль.')).toBeInTheDocument();
  });

  it('отклоняет небезопасный HTTP для удалённого сервера', () => {
    stubApi();
    render(<App />);
    fireEvent.change(screen.getByLabelText('Адрес сервера *'), { target: { value: 'http://example.com' } });
    fireEvent.change(screen.getByLabelText('Логин *'), { target: { value: 'employee' } });
    fireEvent.change(screen.getByLabelText('Пароль *'), { target: { value: 'secret-pass' } });
    fireEvent.click(screen.getByRole('button', { name: 'Войти' }));
    expect(screen.getByText('Для удалённого сервера требуется защищённое соединение HTTPS.')).toBeInTheDocument();
  });

  it('запрещает защищённые разделы и действия при пустом списке прав', async () => {
    stubApi([]);
    render(<App />);
    submitLogin();
    expect(await screen.findByText('Подключение к серверу')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Заказы' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Создать заказ' })).not.toBeInTheDocument();
  });

  it('авторизуется, сворачивает и разворачивает боковое меню', async () => {
    stubApi();
    render(<App />);
    submitLogin();
    expect(await screen.findByText('Баннер 3x2 м')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Свернуть меню' }));
    const expandBtn = screen.getByRole('button', { name: 'Развернуть меню' });
    expect(expandBtn).toBeInTheDocument();
    fireEvent.click(expandBtn);
    expect(screen.getByRole('button', { name: 'Свернуть меню' })).toBeInTheDocument();
  });

  it('переключает список заказов в раздел Архив', async () => {
    stubApi();
    render(<App />);
    submitLogin();
    expect(await screen.findByText('Баннер 3x2 м')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Архив' }));
    expect(await screen.findByText('Архивные визитки')).toBeInTheDocument();
  });

  it('выполняет переходы этапов и заказа через API OpenAPI 0.5 и добавляет комментарий', async () => {
    stubApi();
    render(<App />);
    submitLogin();
    const row = await screen.findByText('Баннер 3x2 м');
    fireEvent.click(row);
    const startStageBtn = await screen.findByRole('button', { name: 'Начать' });
    fireEvent.click(startStageBtn);
    await waitFor(() =>
      expect(fetch).toHaveBeenCalledWith(
        expect.stringContaining(`/api/v1/orders/${order.id}/stages/${orderStages[1].id}/transitions`),
        expect.objectContaining({ method: 'POST' })
      )
    );
    const pauseOrderBtn = await screen.findByRole('button', { name: 'Приостановить' });
    fireEvent.click(pauseOrderBtn);
    await waitFor(() =>
      expect(fetch).toHaveBeenCalledWith(
        expect.stringContaining(`/api/v1/orders/${order.id}/transitions`),
        expect.objectContaining({ method: 'POST' })
      )
    );
    fireEvent.click(screen.getByRole('tab', { name: /Комментарии/i }));
    fireEvent.change(screen.getByLabelText('Текст комментария'), { target: { value: 'Проверено' } });
    fireEvent.click(screen.getByRole('button', { name: 'Отправить комментарий' }));
    expect(await screen.findByText('Проверено')).toBeInTheDocument();
  });

  it('создаёт черновик заказа по OpenAPI 0.5 без ручного номера', async () => {
    stubApi();
    render(<App />);
    submitLogin();
    await screen.findByText('Баннер 3x2 м');
    fireEvent.click(screen.getByRole('button', { name: 'Создать заказ' }));
    fireEvent.change(screen.getByLabelText('Название *'), { target: { value: 'Визитки' } });
    fireEvent.click(screen.getAllByRole('button', { name: 'Создать заказ' })[1]);
    await waitFor(() => {
      const postCall = vi.mocked(fetch).mock.calls.find(
        ([u, init]) => String(u).endsWith('/api/v1/orders') && init?.method === 'POST'
      );
      expect(postCall).toBeTruthy();
      const body = JSON.parse(String(postCall?.[1]?.body || '{}'));
      expect(body.title).toBe('Визитки');
      expect(body.number).toBeUndefined();
      expect(body.workflowId).toBeUndefined();
    });
  });

  it('сбрасывает сессию при смене адреса сервера и не отправляет токен на новый сервер', async () => {
    stubApi();
    render(<App />);
    submitLogin();
    await screen.findByText('Баннер 3x2 м');
    fireEvent.click(screen.getByRole('button', { name: 'Настройки' }));
    fireEvent.change(screen.getByLabelText('Адрес сервера *'), { target: { value: 'https://other.da.local' } });
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить и проверить' }));
    expect(await screen.findByRole('button', { name: 'Войти' })).toBeInTheDocument();
    const healthCall = vi.mocked(fetch).mock.calls.find(([u]) => String(u) === 'https://other.da.local/health');
    expect(healthCall).toBeTruthy();
    const headers = new Headers(healthCall?.[1]?.headers);
    expect(headers.get('Authorization')).toBeNull();
  });

  it('показывает ошибку загрузки вместо пустого списка при сбое GET /api/v1/orders', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith('/api/v1/auth/login')) {
          return new Response(
            JSON.stringify({ accessToken: 'session-token', expiresAt: '2026-12-26T00:00:00.000Z', user, permissions: fullPermissions }),
            { status: 200 }
          );
        }
        if (url.includes('/api/v1/orders?')) {
          return new Response(JSON.stringify({ message: 'Сервер временно недоступен' }), { status: 503 });
        }
        return new Response(JSON.stringify({ data: [], totalItems: 0, page: 1, pageSize: 100 }), { status: 200 });
      })
    );
    render(<App />);
    submitLogin();
    expect(await screen.findByText('Не удалось загрузить заказы')).toBeInTheDocument();
    expect(screen.queryByText('Заказы не найдены')).not.toBeInTheDocument();
  });

  it('переиспользует Idempotency-Key при повторной отправке заказа после ошибки', async () => {
    let attempts = 0;
    const keys: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method || 'GET';
        if (url.endsWith('/api/v1/auth/login')) {
          return new Response(
            JSON.stringify({ accessToken: 'session-token', expiresAt: '2026-12-26T00:00:00.000Z', user, permissions: fullPermissions }),
            { status: 200 }
          );
        }
        if (url.endsWith('/api/v1/orders') && method === 'POST') {
          attempts += 1;
          const headers = new Headers(init?.headers);
          keys.push(headers.get('Idempotency-Key') || '');
          if (attempts === 1) {
            return new Response(JSON.stringify({ message: 'Таймаут' }), { status: 504 });
          }
          return new Response(JSON.stringify({ ...order, number: 'DA-2026-005', title: 'Буклеты', state: 'draft' }), {
            status: 201,
            headers: { ETag: '"etag-5"' }
          });
        }
        if (url.includes('/api/v1/orders?')) {
          return new Response(JSON.stringify({ data: [order], totalItems: 1, page: 1, pageSize: 20 }), { status: 200 });
        }
        return new Response(JSON.stringify({ data: [], totalItems: 0, page: 1, pageSize: 100 }), { status: 200 });
      })
    );
    render(<App />);
    submitLogin();
    await screen.findByText('Баннер 3x2 м');
    fireEvent.click(screen.getByRole('button', { name: 'Создать заказ' }));
    fireEvent.change(screen.getByLabelText('Название *'), { target: { value: 'Буклеты' } });
    fireEvent.click(screen.getAllByRole('button', { name: 'Создать заказ' })[1]);
    await waitFor(() => expect(attempts).toBe(1));
    fireEvent.click(screen.getAllByRole('button', { name: 'Создать заказ' })[1]);
    await waitFor(() => expect(attempts).toBe(2));
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
  });

  it('очищает пароль после входа и сбрасывает все данные при выходе', async () => {
    stubApi();
    render(<App />);
    submitLogin();
    expect(await screen.findByText('Баннер 3x2 м')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Выйти' }));
    const passwordInput = (await screen.findByLabelText('Пароль *')) as HTMLInputElement;
    expect(passwordInput.value).toBe('');
    expect(screen.queryByText('Баннер 3x2 м')).not.toBeInTheDocument();
  });

  it('отклоняет вход внешней учётной записи (client/partner) в кабинет сотрудника', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith('/api/v1/auth/login')) {
          return new Response(
            JSON.stringify({
              accessToken: 'client-token',
              expiresAt: '2026-12-26T00:00:00.000Z',
              user: { ...user, kind: 'client' },
              permissions: ['orders.read']
            }),
            { status: 200 }
          );
        }
        return new Response(null, { status: 204 });
      })
    );
    render(<App />);
    submitLogin();
    expect(await screen.findByText('Доступ к desktop-приложению разрешён только активным сотрудникам.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Войти' })).toBeInTheDocument();
  });

  it('сохраняет зависимости, обязательность, готовность и режим согласования при редактировании этапов заказа', async () => {
    const detailedStages = [
      {
        ...orderStages[0],
        required: true,
        readiness: ['manual', 'materials'],
        dependsOnPositions: [],
        approvalMode: 'employee'
      },
      {
        ...orderStages[1],
        required: false,
        readiness: ['approvals'],
        dependsOnPositions: [0],
        approvalMode: 'client'
      }
    ];
    let savedPayload: unknown = null;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method || 'GET';
        if (url.endsWith('/api/v1/auth/login')) {
          return new Response(
            JSON.stringify({ accessToken: 'session-token', expiresAt: '2026-12-26T00:00:00.000Z', user, permissions: fullPermissions }),
            { status: 200 }
          );
        }
        if (url.includes('/api/v1/orders?')) {
          return new Response(JSON.stringify({ data: [order], totalItems: 1, page: 1, pageSize: 20 }), { status: 200 });
        }
        if (url.endsWith(`/api/v1/orders/${order.id}`) && method === 'GET') {
          return new Response(JSON.stringify(order), { status: 200, headers: { ETag: '"etag-1"' } });
        }
        if (url.endsWith(`/api/v1/orders/${order.id}/stages?page=1&pageSize=100`)) {
          return new Response(JSON.stringify({ data: detailedStages, totalItems: 2, page: 1, pageSize: 100 }), {
            status: 200,
            headers: { ETag: '"st-1"' }
          });
        }
        if (url.endsWith(`/api/v1/orders/${order.id}/stages`) && method === 'PUT') {
          savedPayload = JSON.parse(String(init?.body || '[]'));
          return new Response(JSON.stringify(detailedStages), { status: 200, headers: { ETag: '"st-2"' } });
        }
        return new Response(JSON.stringify({ data: [], totalItems: 0, page: 1, pageSize: 100 }), { status: 200 });
      })
    );
    render(<App />);
    submitLogin();
    fireEvent.click(await screen.findByText('Баннер 3x2 м'));
    fireEvent.click(await screen.findByRole('button', { name: 'Настроить этапы' }));
    const saveBtns = screen.getAllByRole('button', { name: 'Сохранить' });
    fireEvent.click(saveBtns[0]);
    await waitFor(() => expect(savedPayload).toBeTruthy());
    const list = savedPayload as Array<Record<string, unknown>>;
    expect(list[0].required).toBe(true);
    expect(list[0].readiness).toEqual(['manual', 'materials']);
    expect(list[0].approvalMode).toBe('employee');
    expect(list[1].required).toBe(false);
    expect(list[1].readiness).toEqual(['approvals']);
    expect(list[1].dependsOnPositions).toEqual([0]);
    expect(list[1].approvalMode).toBe('client');
  });

  it('разрешает вход администратора и согласует закреплённый материал с If-Match ревизией', async () => {
    const docLink = {
      id: '00000000-0000-4000-8000-000000000501',
      fileId: '00000000-0000-4000-8000-000000000502',
      versionId: '00000000-0000-4000-8000-000000000503',
      category: 'final',
      required: true,
      audiences: ['internal', 'client'],
      approvalMode: 'employee',
      state: 'active',
      name: 'maket.pdf',
      size: 65536,
      sha256: 'a'.repeat(64),
      revision: 2
    };
    const captured: { ifMatch: string | null; body: Record<string, unknown> | null } = { ifMatch: null, body: null };
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method || 'GET';
        if (url.endsWith('/api/v1/auth/login')) {
          return new Response(
            JSON.stringify({
              accessToken: 'admin-token',
              expiresAt: '2026-12-26T00:00:00.000Z',
              user: { ...user, kind: 'administrator' },
              permissions: fullPermissions
            }),
            { status: 200 }
          );
        }
        if (url.includes('/api/v1/orders?')) {
          return new Response(JSON.stringify({ data: [order], totalItems: 1, page: 1, pageSize: 20 }), { status: 200 });
        }
        if (url.endsWith(`/api/v1/orders/${order.id}`) && method === 'GET') {
          return new Response(JSON.stringify(order), { status: 200, headers: { ETag: '"etag-1"' } });
        }
        if (url.includes(`/api/v1/orders/${order.id}/documents?`)) {
          return new Response(JSON.stringify({ data: [docLink], totalItems: 1, page: 1, pageSize: 100 }), { status: 200 });
        }
        if (url.endsWith(`/api/v1/orders/${order.id}/documents/${docLink.id}/approvals`) && method === 'GET') {
          return new Response(JSON.stringify({ satisfied: false, data: [] }), { status: 200 });
        }
        if (url.endsWith(`/api/v1/orders/${order.id}/documents/${docLink.id}/approvals`) && method === 'POST') {
          captured.ifMatch = new Headers(init?.headers).get('If-Match');
          captured.body = JSON.parse(String(init?.body || '{}'));
          return new Response(JSON.stringify({ ...docLink, revision: 3 }), { status: 200 });
        }
        return new Response(JSON.stringify({ data: [], totalItems: 0, page: 1, pageSize: 100 }), { status: 200 });
      })
    );
    render(<App />);
    submitLogin();
    fireEvent.click(await screen.findByText('Баннер 3x2 м'));
    fireEvent.click(await screen.findByRole('tab', { name: /Материалы/i }));
    fireEvent.click(await screen.findByRole('button', { name: 'Одобрить' }));
    await waitFor(() => expect(captured.body).toBeTruthy());
    expect(captured.ifMatch).toBe(`"${docLink.id}:${docLink.revision}"`);
    expect(captured.body?.decision).toBe('approved');
    expect(captured.body?.versionId).toBe(docLink.versionId);
  });
});
