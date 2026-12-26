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

const permissions = [
  'orders.read',
  'orders.write',
  'orders.archive',
  'workflows.read',
  'workflows.write',
  'comments.read',
  'comments.write',
  'orders.history.read',
  'orders.participants.manage',
  'orders.internal.read',
  'orders.stages.manage',
  'files.read',
  'files.upload',
  'files.manage',
  'intake.read',
  'intake.manage',
  'audit.read'
];

const stages = [
  { id: '00000000-0000-4000-8000-000000000011', name: 'Приём макета', externalStatus: 'В работе', position: 0 },
  { id: '00000000-0000-4000-8000-000000000012', name: 'Печать', externalStatus: 'В печати', position: 1 }
];

const workflow = {
  id: '00000000-0000-4000-8000-000000000010',
  name: 'Основной процесс',
  archived: false,
  stages
};

const order = {
  id: '00000000-0000-4000-8000-000000000099',
  number: 'DA-2026-001',
  title: 'Баннер 3x2 м',
  clientId: '00000000-0000-4000-8000-000000000020',
  partnerIds: [],
  assigneeIds: [],
  deadline: null,
  workflowId: workflow.id,
  createdAt: '2026-12-25T10:00:00.000Z',
  updatedAt: '2026-12-25T10:00:00.000Z',
  archived: false,
  externalStatus: 'В работе',
  currentStageId: stages[0].id
};

const archivedOrder = {
  ...order,
  id: '00000000-0000-4000-8000-000000000100',
  number: 'DA-2026-000',
  title: 'Архивные визитки',
  archived: true
};

function stubApi() {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method || 'GET';
      if (url.endsWith('/health')) return new Response(JSON.stringify({ status: 'ok' }), { status: 200 });
      if (url.endsWith('/api/v1/auth/login')) {
        return new Response(
          JSON.stringify({ accessToken: 'session-token', expiresAt: '2026-12-26T00:00:00.000Z', user, permissions }),
          { status: 200 }
        );
      }
      if (url.endsWith('/api/v1/workflows?page=1&pageSize=100')) {
        return new Response(JSON.stringify({ data: [workflow], totalItems: 1, page: 1, pageSize: 100 }), { status: 200 });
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
        return new Response(JSON.stringify({ data: stages, totalItems: 2, page: 1, pageSize: 100 }), {
          status: 200,
          headers: { ETag: '"st-1"' }
        });
      }
      if (url.endsWith(`/api/v1/orders/${order.id}/stage`) && method === 'POST') {
        return new Response(JSON.stringify({ ...order, currentStageId: stages[1].id, externalStatus: 'В печати' }), {
          status: 200,
          headers: { ETag: '"etag-2"' }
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
        return new Response(JSON.stringify({ ...order, number: 'DA-2026-002', title: 'Визитки' }), {
          status: 201,
          headers: { ETag: '"etag-new"' }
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

  it('открывает карточку заказа, переключает этап и добавляет комментарий', async () => {
    stubApi();
    render(<App />);
    submitLogin();
    const row = await screen.findByText('Баннер 3x2 м');
    fireEvent.click(row);
    const stageBtn = await screen.findByRole('button', { name: /Печать/i });
    fireEvent.click(stageBtn);
    await waitFor(() =>
      expect(fetch).toHaveBeenCalledWith(
        expect.stringContaining(`/api/v1/orders/${order.id}/stage`),
        expect.objectContaining({ method: 'POST' })
      )
    );
    fireEvent.click(screen.getByRole('tab', { name: /Комментарии/i }));
    fireEvent.change(screen.getByLabelText('Текст комментария'), { target: { value: 'Проверено' } });
    fireEvent.click(screen.getByRole('button', { name: 'Отправить комментарий' }));
    expect(await screen.findByText('Проверено')).toBeInTheDocument();
  });

  it('создаёт заказ без ручного номера через POST /api/v1/orders', async () => {
    stubApi();
    render(<App />);
    submitLogin();
    await screen.findByText('Баннер 3x2 м');
    fireEvent.click(screen.getByRole('button', { name: 'Создать заказ' }));
    await screen.findByRole('option', { name: 'Основной процесс' });
    fireEvent.change(screen.getByLabelText('Название *'), { target: { value: 'Визитки' } });
    fireEvent.change(screen.getByLabelText('Клиент (UUID) *'), { target: { value: '00000000-0000-4000-8000-000000000020' } });
    fireEvent.click(screen.getAllByRole('button', { name: 'Создать заказ' })[1]);
    await waitFor(() =>
      expect(fetch).toHaveBeenCalledWith(
        expect.stringContaining('/api/v1/orders'),
        expect.objectContaining({ method: 'POST' })
      )
    );
  });
});
