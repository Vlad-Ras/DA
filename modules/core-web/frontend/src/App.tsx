import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from "react";
import {
  Badge,
  Button,
  ClipboardList,
  EmptyState,
  Eye,
  EyeOff,
  FileText,
  History,
  Inbox,
  InputField,
  Layers,
  Loading,
  LogOut,
  Menu,
  Navigation,
  Notice,
  Panel,
  Settings,
  UserRound,
} from "@da/ui";
import {
  ApiClient,
  ApiError,
  can,
  isIdentity,
  isInternal,
  isSession,
  type Identity,
  type Session,
  useAction,
} from "./api";
import { ErrorNotice } from "./feedback";
import { PreferencesProvider, usePreferences } from "./preferences";
import { TasksPage, TaskDetail } from "./partner-pages";
import { InquiriesPage, InquiryDetail } from "./inquiry-pages";
import { NotificationsPage } from "./notification-pages";
import { NewOrder, OrderDetail, OrderList } from "./order-pages";
import {
  NewWorkflow,
  Numbering,
  WorkflowDetail,
  Workflows,
} from "./workflow-pages";

const kindNames: Record<Identity["user"]["kind"], string> = {
  administrator: "Администратор",
  employee: "Сотрудник",
  client: "Клиент",
  partner: "Партнёр",
};
function Login({ onLogin }: { onLogin: (session: Session) => void }) {
  const [login, setLogin] = useState("");
  const [password, setPassword] = useState("");
  const [visible, setVisible] = useState(false);
  const api = useMemo(() => new ApiClient(), []);
  const action = useAction();
  const submit = (e: FormEvent) => {
    e.preventDefault();
    void action.run(async () => {
      const result = await api.request<unknown>("/api/v1/auth/login", {
        method: "POST",
        body: { login, password },
      });
      if (!isSession(result.data))
        throw new ApiError(
          503,
          "INVALID_SESSION",
          "Сервис авторизации не подтвердил сессию.",
        );
      setPassword("");
      onLogin(result.data);
    });
  };
  return (
    <main className="login-layout">
      <div className="login-identity">
        <div className="brand-word">
          DA
          <span className="brand-palette" aria-hidden="true">
            <i />
            <i />
            <i />
          </span>
        </div>
        <p className="login-eyebrow">Система управления типографией</p>
        <h2>DA · Производство</h2>
        <p>Рабочее пространство для сотрудников, клиентов и партнёров.</p>
      </div>
      <div className="login-content">
        <Panel className="login-panel">
          <div className="stack">
            <div className="brand-word mobile-brand">DA</div>
            <div>
              <h1>Вход в систему</h1>
              <p className="muted">Используйте свою учётную запись DA.</p>
            </div>
            <form className="stack" onSubmit={submit}>
              <ErrorNotice error={action.error} />
              <InputField
                id="login-name"
                label="Имя учётной записи"
                autoComplete="username"
                value={login}
                required
                maxLength={128}
                onChange={(e) => setLogin(e.target.value)}
              />
              <div className="password-line">
                <InputField
                  id="login-password"
                  label="Пароль"
                  autoComplete="current-password"
                  type={visible ? "text" : "password"}
                  value={password}
                  required
                  maxLength={128}
                  onChange={(e) => setPassword(e.target.value)}
                />
                <Button
                  aria-label={visible ? "Скрыть пароль" : "Показать пароль"}
                  aria-pressed={visible}
                  onClick={() => setVisible((v) => !v)}
                >
                  {visible ? (
                    <EyeOff aria-hidden="true" />
                  ) : (
                    <Eye aria-hidden="true" />
                  )}
                </Button>
              </div>
              <Button variant="primary" type="submit" disabled={action.busy}>
                {action.busy ? "Проверяем учётную запись…" : "Войти"}
              </Button>
            </form>
            <p className="da-hint">
              Если учётной записи нет, обратитесь к администратору системы.
            </p>
          </div>
        </Panel>
      </div>
    </main>
  );
}
function Profile({
  identity,
  refresh,
}: {
  identity: Identity;
  refresh: () => void;
}) {
  return (
    <div className="stack">
      <h1>Профиль</h1>
      <Panel>
        <div className="row-between">
          <h2>{identity.user.displayName}</h2>
          <Badge tone="success">Активный аккаунт</Badge>
        </div>
        <dl className="details-grid">
          <div>
            <dt>Имя учётной записи</dt>
            <dd>{identity.user.login}</dd>
          </div>
          <div>
            <dt>Тип пользователя</dt>
            <dd>{kindNames[identity.user.kind]}</dd>
          </div>
          <div>
            <dt>Идентификатор</dt>
            <dd className="identifier">{identity.user.id}</dd>
          </div>
        </dl>
        <Button onClick={refresh}>Проверить актуальные разрешения</Button>
      </Panel>
    </div>
  );
}
function SettingsPage({
  identity,
  navigate,
}: {
  identity: Identity;
  navigate: (page: string) => void;
}) {
  return (
    <div className="stack">
      <h1>Настройки</h1>
      <div className="settings-grid">
        {can(identity, "workflows.read", true) && (
          <Panel>
            <div className="stack">
              <Layers aria-hidden="true" />
              <h2>Шаблоны процессов</h2>
              <p className="muted">
                Этапы, зависимости, поля и неизменяемые версии.
              </p>
              <Button onClick={() => navigate("workflows")}>
                Открыть шаблоны
              </Button>
            </div>
          </Panel>
        )}
        {can(identity, "orders.numbering.manage", true) && (
          <Panel>
            <div className="stack">
              <Settings aria-hidden="true" />
              <h2>Нумерация</h2>
              <p className="muted">Формат новых заказов и период сброса.</p>
              <Button onClick={() => navigate("numbering")}>
                Настроить номера
              </Button>
            </div>
          </Panel>
        )}
        {isInternal(identity) &&
          identity.permissions.some((p) =>
            [
              "users.read",
              "roles.read",
              "mail.manage",
              "backups.read",
            ].includes(p),
          ) && (
            <Panel>
              <div className="stack">
                <UserRound aria-hidden="true" />
                <h2>Администрирование</h2>
                <p className="muted">
                  Учётные записи, роли и параметры модуля D.
                </p>
                <a className="link-button" href="/admin/">
                  Открыть администрирование
                </a>
              </div>
            </Panel>
          )}
      </div>
    </div>
  );
}
const uuidPattern =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
function WorkspaceBody({
  api,
  identity,
  onLogout,
  refresh,
}: {
  api: ApiClient;
  identity: Identity;
  onLogout: () => void;
  refresh: () => void;
}) {
  const initial = () =>
    typeof window === "undefined" ? "" : window.location.hash.slice(1);
  const [route, setRoute] = useState(initial);
  const [menu, setMenu] = useState(false);
  const [temporaryCollapsed, setTemporaryCollapsed] = useState<boolean | null>(
    null,
  );
  const preference = usePreferences();
  const collapsed = preference.editable
    ? preference.value.sidebarCollapsed
    : (temporaryCollapsed ?? preference.value.sidebarCollapsed);
  const setCollapsed = (value: boolean) => {
    if (preference.editable)
      preference.save({ ...preference.value, sidebarCollapsed: value });
    else setTemporaryCollapsed(value);
  };
  const logout = useAction();
  const navigate = (page: string) => {
    window.location.hash = page;
    setRoute(page);
    setMenu(false);
  };
  useEffect(() => {
    const update = () => {
      setRoute(initial());
      setMenu(false);
    };
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);
  const internal = isInternal(identity);
  const nav = [
    ...(identity.user.kind !== "partner" &&
    (can(identity, "orders.read") || can(identity, "orders.write", true))
      ? [{ id: "orders", label: "Заказы", icon: ClipboardList }]
      : []),
    ...(identity.user.kind !== "partner" && can(identity, "files.read")
      ? [{ id: "files", label: "Файлы", icon: FileText }]
      : []),
    ...(can(identity, "orders.partner_tasks.read") &&
    identity.user.kind !== "client"
      ? [{ id: "tasks", label: "Задания", icon: Layers }]
      : []),
    ...(can(identity, "inquiries.read") && identity.user.kind !== "partner"
      ? [{ id: "inquiries", label: "Обращения", icon: Inbox }]
      : []),
    ...(can(identity, "notifications.read")
      ? [{ id: "notifications", label: "Уведомления", icon: Inbox }]
      : []),
    ...(can(identity, "intake.read", true)
      ? [{ id: "intake", label: "Входящие", icon: Inbox }]
      : []),
    ...(can(identity, "audit.read", true) ||
    can(identity, "orders.history.read", true)
      ? [{ id: "history", label: "Журнал", icon: History }]
      : []),
    ...(internal &&
    (can(identity, "workflows.read", true) ||
      can(identity, "orders.numbering.manage", true) ||
      identity.permissions.some((p) =>
        ["users.read", "roles.read", "mail.manage", "backups.read"].includes(p),
      ))
      ? [{ id: "settings", label: "Настройки", icon: Settings }]
      : []),
    { id: "profile", label: "Профиль", icon: UserRound },
  ];
  const page = route || nav[0]?.id || "profile";
  const parts = page.split("/");
  const section = parts[0],
    id = parts[1];
  const access =
    section === "settings" || section === "workflows" || section === "numbering"
      ? nav.some((n) => n.id === "settings")
      : nav.some((n) => n.id === section);
  let content;
  if (!access)
    content = (
      <Notice tone="warning">
        Этот раздел недоступен с текущими разрешениями.
      </Notice>
    );
  else if (section === "orders")
    content =
      id === "new" ? (
        <NewOrder api={api} identity={identity} navigate={navigate} />
      ) : id && uuidPattern.test(id) ? (
        <OrderDetail
          key={id}
          api={api}
          identity={identity}
          id={id}
          navigate={navigate}
        />
      ) : id ? (
        <EmptyState title="Заказ не найден" />
      ) : (
        <OrderList api={api} identity={identity} navigate={navigate} />
      );
  else if (section === "tasks")
    content =
      id && parts[2] && uuidPattern.test(id) && uuidPattern.test(parts[2]) ? (
        <TaskDetail
          key={parts[2]}
          api={api}
          identity={identity}
          orderId={id}
          taskId={parts[2]}
          navigate={navigate}
        />
      ) : id ? (
        <EmptyState title="Задание не найдено" />
      ) : (
        <TasksPage api={api} identity={identity} navigate={navigate} />
      );
  else if (section === "inquiries")
    content =
      id && uuidPattern.test(id) ? (
        <InquiryDetail
          key={id}
          api={api}
          identity={identity}
          id={id}
          navigate={navigate}
        />
      ) : id ? (
        <EmptyState title="Обращение не найдено" />
      ) : (
        <InquiriesPage api={api} identity={identity} navigate={navigate} />
      );
  else if (section === "notifications")
    content = (
      <NotificationsPage api={api} identity={identity} navigate={navigate} />
    );
  else if (section === "workflows")
    content =
      id === "new" ? (
        <NewWorkflow api={api} identity={identity} navigate={navigate} />
      ) : id && uuidPattern.test(id) ? (
        <WorkflowDetail
          key={id}
          api={api}
          identity={identity}
          id={id}
          navigate={navigate}
        />
      ) : id ? (
        <EmptyState title="Шаблон не найден" />
      ) : (
        <Workflows api={api} identity={identity} navigate={navigate} />
      );
  else if (section === "numbering")
    content = <Numbering api={api} identity={identity} />;
  else if (section === "settings")
    content = <SettingsPage identity={identity} navigate={navigate} />;
  else if (section === "profile")
    content = <Profile identity={identity} refresh={refresh} />;
  else if (section === "history")
    content = (
      <div className="stack">
        <h1>Журнал</h1>
        <Panel>
          <h2>История заказов</h2>
          <p>
            История действий доступна в карточке каждого разрешённого заказа.
          </p>
          <div className="actions">
            {can(identity, "orders.read") && (
              <Button onClick={() => navigate("orders")}>Открыть заказы</Button>
            )}
            {can(identity, "audit.read", true) && (
              <a className="link-button" href="/admin/">
                Центральный журнал
              </a>
            )}
          </div>
        </Panel>
      </div>
    );
  else
    content = (
      <div className="stack">
        <h1>{section === "files" ? "Файлы" : "Входящие"}</h1>
        <Panel>
          <Notice title="Раздел ещё подключается">
            Интерфейс файлового модуля B не встроен. Данные не имитируются;
            раздел появится после согласованной интеграции.
          </Notice>
        </Panel>
      </div>
    );
  const selected =
    section === "workflows" || section === "numbering" ? "settings" : section;
  return (
    <div
      className={`workspace ${collapsed ? "sidebar-collapsed" : ""} ${menu ? "mobile-menu-open" : ""}`}
    >
      <a
        className="skip-link"
        href="#main-content"
        onClick={(e) => {
          e.preventDefault();
          document.getElementById("main-content")?.focus();
          document.getElementById("main-content")?.scrollIntoView();
        }}
      >
        Перейти к содержимому
      </a>
      <aside className="sidebar">
        <div className="sidebar-brand">
          <span className="brand-word">DA</span>
          <span className="sidebar-caption">
            {internal ? "Производство" : "Кабинет"}
          </span>
          <button
            className="collapse-toggle"
            aria-label="Свернуть меню"
            aria-pressed={collapsed}
            disabled={preference.busy}
            onClick={() => setCollapsed(!collapsed)}
          >
            <Menu aria-hidden="true" />
          </button>
        </div>
        <Navigation
          items={nav.map(({ id: navId, label, icon: Icon }) => ({
            id: navId,
            label,
            icon: <Icon aria-hidden="true" />,
            href: `#${navId}`,
          }))}
          selected={selected}
          onNavigate={() => setMenu(false)}
        />
        <div className="sidebar-footer">
          <p>DA · Система управления</p>
        </div>
      </aside>
      <div className="workspace-main">
        <header className="topbar">
          <Button
            className="mobile-toggle"
            aria-label="Меню"
            aria-expanded={menu}
            onClick={() => setMenu((v) => !v)}
          >
            <Menu aria-hidden="true" />
          </Button>
          <div className="topbar-context">
            <span className="brand-word mobile-word">DA</span>
            <span>{internal ? "Рабочее пространство" : "Личный кабинет"}</span>
          </div>
          <div className="topbar-user">
            <div className="user-name">
              <strong>{identity.user.displayName}</strong>
              <span>{kindNames[identity.user.kind]}</span>
            </div>
            <Button
              aria-label="Выйти из системы"
              disabled={logout.busy}
              onClick={() =>
                void logout.run(async () => {
                  await api.request("/api/v1/auth/logout", { method: "POST" });
                  onLogout();
                })
              }
            >
              <LogOut aria-hidden="true" />
              <span className="logout-label">Выйти</span>
            </Button>
          </div>
        </header>
        <main id="main-content" tabIndex={-1} className="workspace-content">
          <ErrorNotice error={logout.error} />
          {Boolean(logout.error) && (
            <Button onClick={onLogout}>Закрыть локальный сеанс</Button>
          )}
          {content}
        </main>
      </div>
    </div>
  );
}
export function Workspace(props: Parameters<typeof WorkspaceBody>[0]) {
  return (
    <PreferencesProvider api={props.api} identity={props.identity}>
      <WorkspaceBody {...props} />
    </PreferencesProvider>
  );
}
export function App() {
  const [session, setSession] = useState<Session | null>(null);
  const [identity, setIdentity] = useState<Identity | null>(null);
  const [blocked, setBlocked] = useState<unknown>(null);
  const logout = useCallback(() => {
    setSession(null);
    setIdentity(null);
    setBlocked(null);
  }, []);
  const api = useMemo(
    () =>
      new ApiClient(session?.accessToken, logout, undefined, session?.user.id),
    [session?.accessToken, session?.user.id, logout],
  );
  const sequence = useRef(0);
  const check = useCallback(
    async (signal?: AbortSignal) => {
      if (!session) return;
      const request = ++sequence.current;
      try {
        const result = await api.get<unknown>("/api/v1/auth/me", signal);
        if (signal?.aborted || request !== sequence.current) return;
        if (!isIdentity(result.data) || result.data.user.id !== session.user.id)
          throw new ApiError(
            403,
            "INVALID_IDENTITY",
            "Сервис не подтвердил личность.",
          );
        setIdentity(result.data);
        setBlocked(null);
      } catch (error) {
        if (signal?.aborted || request !== sequence.current) return;
        if (error instanceof ApiError && error.status === 401) {
          logout();
          return;
        }
        setIdentity(null);
        setBlocked(error);
      }
    },
    [api, session, logout],
  );
  useEffect(() => {
    if (!session) return;
    const controller = new AbortController();
    void check(controller.signal);
    const interval = setInterval(() => {
      if (document.visibilityState === "visible") void check(controller.signal);
    }, 30000);
    const visibility = () => {
      if (document.visibilityState === "visible") void check(controller.signal);
    };
    document.addEventListener("visibilitychange", visibility);
    const expiry = setTimeout(
      logout,
      Math.min(
        2147483647,
        Math.max(0, Date.parse(session.expiresAt) - Date.now()),
      ),
    );
    return () => {
      controller.abort();
      clearInterval(interval);
      clearTimeout(expiry);
      document.removeEventListener("visibilitychange", visibility);
    };
  }, [session, check, logout]);
  if (!session)
    return (
      <Login
        onLogin={(s) => {
          setIdentity(null);
          setSession(s);
        }}
      />
    );
  if (!identity)
    return (
      <main className="session-state">
        <Panel>
          <div className="stack">
            <div className="brand-word">DA</div>
            {blocked ? (
              <>
                <h1>Сервис авторизации недоступен</h1>
                <ErrorNotice error={blocked} retry={() => void check()} />
                <Button onClick={logout}>Выйти</Button>
              </>
            ) : (
              <Loading>Подтверждаем учётную запись…</Loading>
            )}
          </div>
        </Panel>
      </main>
    );
  return (
    <Workspace
      key={JSON.stringify([
        identity.user.id,
        identity.user.kind,
        identity.permissions.slice().sort(),
      ])}
      api={api}
      identity={identity}
      onLogout={logout}
      refresh={() => void check()}
    />
  );
}
