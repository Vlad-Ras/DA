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

describe('DA Desktop — исправления 1–4', () => {
  it('1. сохраняет свежие данные и ETag карточки заказа после перехода этапа', async () => {
    let getCount = 0;
    let pauseIfMatch: string | null = null;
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
          getCount += 1;
          const etagVal = getCount >= 3 ? '"etag-fresh-3"' : `"etag-${getCount}"`;
          const statusVal = getCount >= 3 ? 'В печати (свежий)' : order.externalStatus;
          return new Response(JSON.stringify({ ...order, externalStatus: statusVal }), {
            status: 200,
            headers: { ETag: etagVal }
          });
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
            headers: { ETag: '"etag-stage-done"' }
          });
        }
        if (url.endsWith(`/api/v1/orders/${order.id}/transitions`) && method === 'POST') {
          pauseIfMatch = new Headers(init?.headers).get('If-Match');
          return new Response(JSON.stringify({ ...order, state: 'paused' }), {
            status: 200,
            headers: { ETag: '"etag-paused"' }
          });
        }
        return new Response(JSON.stringify({ data: [], totalItems: 0, page: 1, pageSize: 100 }), { status: 200 });
      })
    );
    render(<App />);
    submitLogin();
    fireEvent.click(await screen.findByText('Баннер 3x2 м'));
    fireEvent.click(await screen.findByRole('button', { name: 'Начать' }));
    expect(await screen.findByText('В печати (свежий)')).toBeInTheDocument();
    fireEvent.click(await screen.findByRole('button', { name: 'Приостановить' }));
    await waitFor(() => expect(pauseIfMatch).toBe('"etag-fresh-3"'));
  });

  it('2. не выводит сообщение об успешной привязке материала, пока сервер не подтвердил состояние active', async () => {
    const fileItem = {
      id: '00000000-0000-4000-8000-000000000601',
      orderId: order.id,
      deleted: false,
      currentVersion: {
        id: '00000000-0000-4000-8000-000000000602',
        fileId: '00000000-0000-4000-8000-000000000601',
        number: 1,
        name: 'banner.pdf',
        mediaType: 'application/pdf',
        size: 10000,
        sha256: 'b'.repeat(64),
        authorId: user.id,
        createdAt: '2026-12-25T10:00:00.000Z',
        source: 'local',
        visibility: 'internal'
      }
    };
    const pendingDoc = {
      id: '00000000-0000-4000-8000-000000000603',
      fileId: fileItem.id,
      versionId: fileItem.currentVersion.id,
      stageId: null,
      category: 'working',
      required: true,
      audiences: ['internal'],
      approvalMode: 'employee',
      state: 'pending',
      name: 'banner.pdf',
      size: 10000,
      sha256: 'b'.repeat(64),
      revision: 1
    };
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
        if (url.includes('/api/v1/files?')) {
          return new Response(JSON.stringify({ data: [fileItem], totalItems: 1, page: 1, pageSize: 100 }), { status: 200 });
        }
        if (url.endsWith(`/api/v1/orders/${order.id}/documents`) && method === 'POST') {
          return new Response(JSON.stringify(pendingDoc), { status: 201, headers: { ETag: '"doc-1"' } });
        }
        if (url.endsWith(`/api/v1/orders/${order.id}/documents/${pendingDoc.id}/reconcile`) && method === 'POST') {
          return new Response(JSON.stringify({ message: 'Служба файлов временно недоступна' }), { status: 503 });
        }
        return new Response(JSON.stringify({ data: [], totalItems: 0, page: 1, pageSize: 100 }), { status: 200 });
      })
    );
    render(<App />);
    submitLogin();
    fireEvent.click(await screen.findByText('Баннер 3x2 м'));
    fireEvent.click(await screen.findByRole('tab', { name: /Материалы/i }));
    fireEvent.click(await screen.findByRole('button', { name: 'На согласование' }));
    expect(await screen.findByText('Служба файлов временно недоступна')).toBeInTheDocument();
    expect(screen.queryByText(/закреплён за заказом/i)).not.toBeInTheDocument();
  });

  it('3. не публикует шаблон этапов автоматически при его выборе в создании заказа и карточке', async () => {
    let publishCalls = 0;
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
        if (url.endsWith('/api/v1/workflows?page=1&pageSize=100')) {
          return new Response(JSON.stringify({ data: [workflow], totalItems: 1, page: 1, pageSize: 100 }), { status: 200 });
        }
        if (url.includes(`/api/v1/workflows/${workflow.id}/versions`)) {
          return new Response(JSON.stringify({ data: [], totalItems: 0, page: 1, pageSize: 100 }), { status: 200 });
        }
        if (url.endsWith(`/api/v1/workflows/${workflow.id}/publish`) && method === 'POST') {
          publishCalls += 1;
          return new Response(JSON.stringify({ id: 'pub-1', version: 1 }), { status: 201 });
        }
        if (url.endsWith('/api/v1/orders') && method === 'POST') {
          return new Response(JSON.stringify({ ...order, number: 'DA-2026-010', title: 'Плакаты', state: 'draft' }), {
            status: 201,
            headers: { ETag: '"etag-10"' }
          });
        }
        if (url.includes('/api/v1/orders?')) {
          return new Response(JSON.stringify({ data: [order], totalItems: 1, page: 1, pageSize: 20 }), { status: 200 });
        }
        if (url.endsWith(`/api/v1/orders/${order.id}`) && method === 'GET') {
          return new Response(JSON.stringify({ ...order, state: 'draft' }), { status: 200, headers: { ETag: '"etag-10"' } });
        }
        return new Response(JSON.stringify({ data: [], totalItems: 0, page: 1, pageSize: 100 }), { status: 200 });
      })
    );
    render(<App />);
    submitLogin();
    await screen.findByText('Баннер 3x2 м');
    fireEvent.click(screen.getByRole('button', { name: 'Создать заказ' }));
    fireEvent.change(screen.getByLabelText('Название *'), { target: { value: 'Плакаты' } });
    fireEvent.click(screen.getAllByRole('button', { name: 'Создать заказ' })[1]);
    expect(await screen.findByText(/не имеет опубликованной версии/i)).toBeInTheDocument();
    expect(publishCalls).toBe(0);
  });

  it('4. переиспользует Idempotency-Key при повторной отправке комментария после обрыва связи', async () => {
    const commentKeys: string[] = [];
    let attempt = 0;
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
        if (url.endsWith(`/api/v1/orders/${order.id}/comments`) && method === 'POST') {
          attempt += 1;
          commentKeys.push(new Headers(init?.headers).get('Idempotency-Key') || '');
          if (attempt === 1) {
            throw new TypeError('Failed to fetch');
          }
          return new Response(
            JSON.stringify({
              id: '00000000-0000-4000-8000-000000000701',
              text: 'Повтор после обрыва',
              visibility: 'internal',
              authorId: user.id,
              createdAt: '2026-12-25T10:15:00.000Z'
            }),
            { status: 201 }
          );
        }
        return new Response(JSON.stringify({ data: [], totalItems: 0, page: 1, pageSize: 100 }), { status: 200 });
      })
    );
    render(<App />);
    submitLogin();
    fireEvent.click(await screen.findByText('Баннер 3x2 м'));
    fireEvent.click(await screen.findByRole('tab', { name: /Комментарии/i }));
    fireEvent.change(screen.getByLabelText('Текст комментария'), { target: { value: 'Повтор после обрыва' } });
    fireEvent.click(screen.getByRole('button', { name: 'Отправить комментарий' }));
    await waitFor(() => expect(attempt).toBe(1));
    fireEvent.click(screen.getByRole('button', { name: 'Отправить комментарий' }));
    expect(await screen.findByText('Повтор после обрыва')).toBeInTheDocument();
    expect(commentKeys.length).toBe(2);
    expect(commentKeys[0]).toBeTruthy();
    expect(commentKeys[1]).toBe(commentKeys[0]);
  });

  it('5. назначает этап на себя, принимает этап и запрашивает подтверждение с причиной при отмене заказа', async () => {
    let assignedUser: string | null = null;
    let acceptedAction: string | null = null;
    let cancelPayload: Record<string, unknown> | null = null;
    let stageAssigned = false;
    let stageAccepted = false;

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method || 'GET';
        if (url.endsWith('/api/v1/auth/login')) {
          return new Response(
            JSON.stringify({
              accessToken: 'session-token',
              expiresAt: '2026-12-26T00:00:00.000Z',
              user,
              permissions: [...fullPermissions, 'orders.stages.assign']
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
        if (url.endsWith(`/api/v1/orders/${order.id}/stages?page=1&pageSize=100`)) {
          return new Response(
            JSON.stringify({
              data: [
                {
                  ...orderStages[1],
                  assigneeId: stageAssigned ? user.id : null,
                  accepted: stageAccepted
                }
              ],
              totalItems: 1,
              page: 1,
              pageSize: 100
            }),
            { status: 200, headers: { ETag: '"st-1"' } }
          );
        }
        if (url.endsWith(`/api/v1/orders/${order.id}/stages/${orderStages[1].id}/assignment`) && method === 'PUT') {
          const body = JSON.parse(String(init?.body || '{}')) as { userId?: string };
          assignedUser = body.userId || null;
          stageAssigned = true;
          return new Response(JSON.stringify({ ...orderStages[1], assigneeId: user.id, accepted: false }), {
            status: 200,
            headers: { ETag: '"etag-2"' }
          });
        }
        if (url.endsWith(`/api/v1/orders/${order.id}/stages/${orderStages[1].id}/assignment/actions`) && method === 'POST') {
          const body = JSON.parse(String(init?.body || '{}')) as { action?: string };
          acceptedAction = body.action || null;
          stageAccepted = true;
          return new Response(JSON.stringify({ ...orderStages[1], assigneeId: user.id, accepted: true }), {
            status: 200,
            headers: { ETag: '"etag-3"' }
          });
        }
        if (url.endsWith(`/api/v1/orders/${order.id}/transitions`) && method === 'POST') {
          cancelPayload = JSON.parse(String(init?.body || '{}')) as Record<string, unknown>;
          return new Response(JSON.stringify({ ...order, state: 'cancelled' }), {
            status: 200,
            headers: { ETag: '"etag-4"' }
          });
        }
        return new Response(JSON.stringify({ data: [], totalItems: 0, page: 1, pageSize: 100 }), { status: 200 });
      })
    );

    render(<App />);
    submitLogin();
    fireEvent.click(await screen.findByText('Баннер 3x2 м'));

    fireEvent.click(await screen.findByRole('button', { name: 'Назначить на себя' }));
    await waitFor(() => expect(assignedUser).toBe(user.id));

    fireEvent.click(await screen.findByRole('button', { name: 'Принять этап' }));
    await waitFor(() => expect(acceptedAction).toBe('accept'));

    fireEvent.click(await screen.findByRole('button', { name: 'Отменить заказ' }));
    expect(await screen.findByText('Отменить заказ?')).toBeInTheDocument();
    expect(cancelPayload).toBeNull();
    fireEvent.change(screen.getByLabelText('Причина *'), { target: { value: 'Отмена клиентом' } });
    fireEvent.click(screen.getByRole('button', { name: 'Подтвердить отмену' }));
    await waitFor(() => expect(cancelPayload).toEqual({ action: 'cancel', reason: 'Отмена клиентом' }));
  });
});
