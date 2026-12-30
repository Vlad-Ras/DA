import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertCircle,
  CalendarDays,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Download,
  ExternalLink,
  Eye,
  EyeOff,
  Files,
  FileText,
  FolderOpen,
  History,
  Inbox,
  LayoutList,
  Link2,
  LogIn,
  LogOut,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  Server,
  Settings,
  SlidersHorizontal,
  Trash2,
  Upload,
  Wifi,
  WifiOff,
  X
} from 'lucide-react';
import { ApiClient, ApiError, validateServerUrl } from './api/client';
import ConfirmDialog from './components/ConfirmDialog';
import OrderDetailModal from './components/OrderDetailModal';
import Status from './components/Status';
import TransferPanel from './components/TransferPanel';
import WorkflowsModal from './components/WorkflowsModal';
import type {
  ApiFile,
  AuditItem,
  FileVersion,
  IntakeItem,
  LocalOpenedFile,
  MaterialSource,
  Order,
  Section,
  Session,
  TransferItem,
  Visibility,
  Workflow
} from './types';
import { useFocusTrap } from './utils/focusTrap';
import { fileFormatLabel, formatBytes, formatDate, formatDateTime, sha256Blob, visibilityLabel } from './utils/format';

const NAV_ITEMS: { id: Section; label: string; icon: typeof LayoutList; perm?: string }[] = [
  { id: 'orders', label: 'Заказы', icon: LayoutList, perm: 'orders.read' },
  { id: 'files', label: 'Файлы', icon: Files, perm: 'files.read' },
  { id: 'incoming', label: 'Входящие', icon: Inbox, perm: 'intake.read' },
  { id: 'journal', label: 'Журнал', icon: History, perm: 'audit.read' },
  { id: 'settings', label: 'Настройки', icon: Settings }
];

const TITLES: Record<Section, string> = {
  orders: 'Заказы',
  files: 'Файлы',
  incoming: 'Входящие',
  journal: 'Журнал',
  settings: 'Настройки'
};

const MIN_FILE_SIZE = 5000;
const MAX_FILE_SIZE = 5000000000;
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

async function persistToken(token: string | null) {
  localStorage.removeItem('da.token');
  if (!window.daDesktop) return;
  if (token) {
    await window.daDesktop.saveSession(token);
  } else {
    await window.daDesktop.clearSession();
  }
}

async function readStoredToken(): Promise<string | null> {
  localStorage.removeItem('da.token');
  if (!window.daDesktop) return null;
  return await window.daDesktop.loadSession();
}

function BrandMark({ compact = false }: { compact?: boolean }) {
  return (
    <span className="da-mark" aria-hidden="true">
      <span className="da-bars">
        <i className="bar-cyan" />
        <i className="bar-yellow" />
        <i className="bar-primary" />
      </span>
      <span className="da-letters">DA</span>
      {!compact && <span className="da-sub">Производство</span>}
    </span>
  );
}

export default function App() {
  const savedBase = localStorage.getItem('da.apiBase') || '';

  const [section, setSection] = useState<Section>('orders');
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [server, setServer] = useState(savedBase);
  const [api] = useState(() => new ApiClient(savedBase, null));

  const [session, setSession] = useState<Session | null>(null);
  const [authRequired, setAuthRequired] = useState(true);
  const [online, setOnline] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ text: string; tone: 'info' | 'success' | 'error' } | null>(null);

  const [login, setLogin] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [authErrors, setAuthErrors] = useState<{ server?: string; login?: string; password?: string }>({});

  const [query, setQuery] = useState('');
  const [archiveFilter, setArchiveFilter] = useState<'active' | 'archived' | 'all'>('active');
  const [sortBy, setSortBy] = useState<'createdAt' | 'deadline' | 'number'>('createdAt');
  const [sortOrder, setSortOrder] = useState<'desc' | 'asc'>('desc');
  const [ordersPage, setOrdersPage] = useState(1);
  const [orders, setOrders] = useState<Order[]>([]);
  const [ordersError, setOrdersError] = useState<string | null>(null);
  const [totalOrders, setTotalOrders] = useState(0);
  const [selected, setSelected] = useState<Order | null>(null);
  const [selectedEtag, setSelectedEtag] = useState<string | null>(null);
  const [detailOpen, setDetailOpen] = useState(false);
  const [workflows, setWorkflows] = useState<Workflow[]>([]);
  const [workflowsOpen, setWorkflowsOpen] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [form, setForm] = useState({
    number: '',
    title: '',
    clientId: '',
    workflowId: '',
    source: '',
    description: '',
    deadline: ''
  });
  const [formErrors, setFormErrors] = useState<Record<string, string>>({});

  const [files, setFiles] = useState<ApiFile[]>([]);
  const [filesError, setFilesError] = useState<string | null>(null);
  const [filesDeletedFilter, setFilesDeletedFilter] = useState(false);
  const [uploadTargetOrderId, setUploadTargetOrderId] = useState('');
  const [uploadVisibility, setUploadVisibility] = useState<Visibility>('internal');
  const [fileDragActive, setFileDragActive] = useState(false);
  const [fileVersionsTarget, setFileVersionsTarget] = useState<ApiFile | null>(null);
  const [fileVersions, setFileVersions] = useState<FileVersion[]>([]);
  const [fileVersionsEtag, setFileVersionsEtag] = useState<string | null>(null);
  const [deleteFileTarget, setDeleteFileTarget] = useState<ApiFile | null>(null);
  const [transfers, setTransfers] = useState<TransferItem[]>([]);
  const [openedFiles, setOpenedFiles] = useState<Record<string, LocalOpenedFile>>({});

  const [incoming, setIncoming] = useState<IntakeItem[]>([]);
  const [incomingError, setIncomingError] = useState<string | null>(null);
  const [incomingFilesMap, setIncomingFilesMap] = useState<Record<string, ApiFile>>({});
  const [incomingOnlyUnassigned, setIncomingOnlyUnassigned] = useState(true);
  const [assignMap, setAssignMap] = useState<Record<string, string>>({});

  const [audit, setAudit] = useState<AuditItem[]>([]);
  const [auditError, setAuditError] = useState<string | null>(null);
  const [auditTotal, setAuditTotal] = useState(0);
  const [auditPage, setAuditPage] = useState(1);
  const [auditTypeFilter, setAuditTypeFilter] = useState('');
  const [auditResultFilter, setAuditResultFilter] = useState('');

  const createModalRef = useRef<HTMLFormElement | null>(null);
  const createOrderKeyRef = useRef<string>(crypto.randomUUID());
  const createOrderSigRef = useRef<string>('');
  const ordersReqSeqRef = useRef<number>(0);
  const transfersRef = useRef<TransferItem[]>([]);
  const activeTransferIdRef = useRef<string | null>(null);
  const abortControllersRef = useRef<Map<string, AbortController>>(new Map());
  const pausedTransfersRef = useRef<Set<string>>(new Set());
  const cancelledTransfersRef = useRef<Set<string>>(new Set());
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const pendingInputOptsRef = useRef<{ orderId: string | null; fileId: string | null; visibility: Visibility; source: MaterialSource }>({
    orderId: null,
    fileId: null,
    visibility: 'internal',
    source: 'local'
  });

  useEffect(() => {
    transfersRef.current = transfers;
  }, [transfers]);

  useFocusTrap(createOpen, createModalRef);

  const permissions = session?.permissions || [];
  const hasPerm = useCallback((code?: string) => !code || permissions.includes(code), [permissions]);

  const showMessage = useCallback((text: string, tone: 'info' | 'success' | 'error' = 'info') => {
    setNotice({ text, tone });
  }, []);

  const clearSessionState = useCallback(
    (clearDownloads = false) => {
      abortControllersRef.current.forEach((ctrl) => ctrl.abort());
      abortControllersRef.current.clear();
      activeTransferIdRef.current = null;
      transfersRef.current = [];
      api.setToken(null);
      void persistToken(null);
      if (clearDownloads && window.daDesktop) {
        void window.daDesktop.clearDownloads();
      }
      setPassword('');
      setSession(null);
      setOrders([]);
      setOrdersError(null);
      setTotalOrders(0);
      setFiles([]);
      setFilesError(null);
      setIncoming([]);
      setIncomingError(null);
      setIncomingFilesMap({});
      setAudit([]);
      setAuditError(null);
      setAuditTotal(0);
      setWorkflows([]);
      setTransfers([]);
      setOpenedFiles({});
      setSelected(null);
      setSelectedEtag(null);
      setDetailOpen(false);
      setCreateOpen(false);
      setWorkflowsOpen(false);
      setFileVersionsTarget(null);
      setDeleteFileTarget(null);
      setAuthRequired(true);
    },
    [api]
  );

  const reportError = useCallback(
    (error: unknown) => {
      if (error instanceof ApiError && error.status === 401) {
        clearSessionState(false);
      }
      const text = error instanceof Error ? error.message : 'Произошла неизвестная ошибка.';
      setNotice({ text, tone: 'error' });
    },
    [clearSessionState]
  );

  const applyServerAddress = useCallback(
    (url: string): { normalized: string; changed: boolean } => {
      const normalized = validateServerUrl(url);
      const previous = api.getBase();
      const changed = Boolean(previous && previous !== normalized);
      if (changed) {
        clearSessionState(true);
      }
      setServer(normalized);
      localStorage.setItem('da.apiBase', normalized);
      api.setBase(normalized);
      return { normalized, changed };
    },
    [api, clearSessionState]
  );

  const loadOrders = useCallback(
    async (opts?: { q?: string; page?: number; archive?: 'active' | 'archived' | 'all' }) => {
      if (!hasPerm('orders.read')) {
        setOrders([]);
        setTotalOrders(0);
        setOrdersError(null);
        return;
      }
      const reqSeq = ++ordersReqSeqRef.current;
      setBusy(true);
      setOrdersError(null);
      const effectiveArchive = opts?.archive ?? archiveFilter;
      try {
        const result = await api.listOrders({
          q: opts?.q ?? query,
          archived: effectiveArchive === 'all' ? undefined : effectiveArchive === 'archived',
          sortBy,
          sortOrder,
          page: opts?.page ?? ordersPage,
          pageSize: 20
        });
        if (reqSeq !== ordersReqSeqRef.current) return;
        setOrders(result.data);
        setTotalOrders(result.totalItems);
        setOnline(true);
      } catch (error) {
        if (reqSeq !== ordersReqSeqRef.current) return;
        const msg = error instanceof Error ? error.message : 'Не удалось загрузить список заказов.';
        setOrdersError(msg);
        reportError(error);
        setOnline(false);
      } finally {
        if (reqSeq === ordersReqSeqRef.current) {
          setBusy(false);
        }
      }
    },
    [api, query, archiveFilter, sortBy, sortOrder, ordersPage, reportError, hasPerm]
  );

  const loadWorkflows = useCallback(async () => {
    if (!hasPerm('workflows.read')) {
      setWorkflows([]);
      return;
    }
    try {
      const result = await api.listWorkflows();
      setWorkflows(result.data);
      const activeList = result.data.filter((w) => !w.archived);
      setForm((old) => {
        if (old.workflowId && activeList.some((w) => w.id === old.workflowId)) return old;
        return { ...old, workflowId: activeList[0]?.id || '' };
      });
    } catch (error) {
      reportError(error);
    }
  }, [api, reportError, hasPerm]);

  const loadFiles = useCallback(async () => {
    if (!hasPerm('files.read')) {
      setFiles([]);
      setFilesError(null);
      return;
    }
    setBusy(true);
    setFilesError(null);
    try {
      const result = await api.listFiles({ deleted: filesDeletedFilter });
      setFiles(result.data);
      setOnline(true);
    } catch (error) {
      const msg = error instanceof Error ? error.message : 'Не удалось загрузить список файлов.';
      setFilesError(msg);
      reportError(error);
      setOnline(false);
    } finally {
      setBusy(false);
    }
  }, [api, filesDeletedFilter, reportError, hasPerm]);

  const loadIncoming = useCallback(async () => {
    if (!hasPerm('intake.read')) {
      setIncoming([]);
      setIncomingError(null);
      return;
    }
    setBusy(true);
    setIncomingError(null);
    try {
      const [intakeRes, filesRes] = await Promise.all([
        api.listIncoming({ assigned: incomingOnlyUnassigned ? false : undefined }),
        hasPerm('files.read') ? api.listFiles({ deleted: false }).catch(() => ({ data: [] as ApiFile[] })) : Promise.resolve({ data: [] as ApiFile[] })
      ]);
      setIncoming(intakeRes.data);
      const map: Record<string, ApiFile> = {};
      for (const f of filesRes.data) map[f.id] = f;
      setIncomingFilesMap(map);
      setOnline(true);
    } catch (error) {
      const msg = error instanceof Error ? error.message : 'Не удалось загрузить входящие материалы.';
      setIncomingError(msg);
      reportError(error);
      setOnline(false);
    } finally {
      setBusy(false);
    }
  }, [api, incomingOnlyUnassigned, reportError, hasPerm]);

  const loadAudit = useCallback(async () => {
    if (!hasPerm('audit.read')) {
      setAudit([]);
      setAuditTotal(0);
      setAuditError(null);
      return;
    }
    setBusy(true);
    setAuditError(null);
    try {
      const result = await api.listAudit({
        objectType: auditTypeFilter || undefined,
        result: auditResultFilter || undefined,
        page: auditPage,
        pageSize: 50
      });
      setAudit(result.data);
      setAuditTotal(result.totalItems);
      setOnline(true);
    } catch (error) {
      const msg = error instanceof Error ? error.message : 'Не удалось загрузить журнал событий.';
      setAuditError(msg);
      reportError(error);
      setOnline(false);
    } finally {
      setBusy(false);
    }
  }, [api, auditTypeFilter, auditResultFilter, auditPage, reportError, hasPerm]);

  const refreshSection = useCallback(async () => {
    if (section === 'orders') await loadOrders();
    else if (section === 'files') await loadFiles();
    else if (section === 'incoming') await loadIncoming();
    else if (section === 'journal') await loadAudit();
  }, [section, loadOrders, loadFiles, loadIncoming, loadAudit]);

  useEffect(() => {
    let active = true;
    void readStoredToken().then((token) => {
      if (!active || !token) {
        if (active) setAuthRequired(true);
        return;
      }
      api.setToken(token);
      api
        .me()
        .then((result) => {
          if (!active) return;
          const isInternalUser = result.user.kind === 'employee' || result.user.kind === 'administrator';
          if (!isInternalUser || !result.user.enabled) {
            api.setToken(null);
            void persistToken(null);
            setAuthRequired(true);
            return;
          }
          setSession({ accessToken: token, expiresAt: '', user: result.user, permissions: result.permissions });
          setAuthRequired(false);
          setOnline(true);
        })
        .catch(() => {
          if (!active) return;
          api.setToken(null);
          void persistToken(null);
          setAuthRequired(true);
        });
    });
    return () => {
      active = false;
    };
  }, [api]);

  useEffect(() => {
    if (!authRequired) {
      const currentNav = NAV_ITEMS.find((n) => n.id === section);
      if (currentNav?.perm && !hasPerm(currentNav.perm)) {
        const firstAllowed = NAV_ITEMS.find((n) => hasPerm(n.perm));
        if (firstAllowed && firstAllowed.id !== section) {
          setSection(firstAllowed.id);
          return;
        }
      }
      void loadWorkflows();
      void refreshSection();
    }
  }, [authRequired, section, hasPerm, loadWorkflows, refreshSection]);

  useEffect(() => {
    if (authRequired || section !== 'orders') return;
    const timer = window.setTimeout(() => {
      void loadOrders({ q: query, page: ordersPage });
    }, 200);
    return () => window.clearTimeout(timer);
  }, [query, archiveFilter, sortBy, sortOrder, ordersPage, authRequired, section, loadOrders]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && createOpen && !busy) setCreateOpen(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [createOpen, busy]);

  async function doLogin(event: React.FormEvent) {
    event.preventDefault();
    const errs: { server?: string; login?: string; password?: string } = {};
    try {
      validateServerUrl(server);
    } catch (error) {
      errs.server = error instanceof Error ? error.message : 'Укажите корректный адрес сервера.';
    }
    if (!login.trim()) errs.login = 'Введите имя учётной записи.';
    if (!password) errs.password = 'Введите пароль.';
    setAuthErrors(errs);
    if (Object.keys(errs).length) return;

    applyServerAddress(server);
    setBusy(true);
    try {
      const result = await api.login(login.trim(), password);
      const isInternalUser = result.user.kind === 'employee' || result.user.kind === 'administrator';
      if (!isInternalUser || !result.user.enabled) {
        api.setToken(result.accessToken);
        try {
          await api.logout();
        } catch {}
        api.setToken(null);
        await persistToken(null);
        setPassword('');
        throw new Error('Доступ к desktop-приложению разрешён только активным сотрудникам.');
      }
      api.setToken(result.accessToken);
      await persistToken(result.accessToken);
      setPassword('');
      setSession(result);
      setAuthRequired(false);
      setOnline(true);
      setNotice(null);
    } catch (error) {
      reportError(error);
    } finally {
      setBusy(false);
    }
  }

  async function doLogout() {
    try {
      await api.logout();
    } catch {}
    clearSessionState(true);
    setNotice(null);
  }

  async function checkConnection(targetUrl = server) {
    let normalized: string;
    try {
      normalized = validateServerUrl(targetUrl);
    } catch (error) {
      const msg = error instanceof Error ? error.message : 'Укажите корректный адрес сервера.';
      setAuthErrors((prev) => ({ ...prev, server: msg }));
      showMessage(msg, 'error');
      return;
    }
    setAuthErrors((prev) => ({ ...prev, server: undefined }));
    setBusy(true);
    try {
      await api.health(normalized);
      setOnline(true);
      showMessage(`Соединение с ${normalized} установлено.`, 'success');
    } catch (error) {
      setOnline(false);
      reportError(error);
    } finally {
      setBusy(false);
    }
  }

  async function openOrder(order: Order) {
    setBusy(true);
    try {
      const fresh = await api.getOrder(order.id);
      setSelected(fresh.data);
      setSelectedEtag(fresh.etag);
      setDetailOpen(true);
      setOnline(true);
    } catch (error) {
      reportError(error);
    } finally {
      setBusy(false);
    }
  }

  async function handleCreateOrder(event: React.FormEvent) {
    event.preventDefault();
    if (busy) return;
    const errs: Record<string, string> = {};
    if (!form.title.trim()) errs.title = 'Укажите название заказа.';
    if (form.clientId.trim() && !UUID_RE.test(form.clientId.trim())) {
      errs.clientId = 'Некорректный формат UUID.';
    }
    setFormErrors(errs);
    if (Object.keys(errs).length) return;

    const payload = {
      title: form.title.trim(),
      ...(form.clientId.trim() ? { clientId: form.clientId.trim() } : {}),
      ...(form.source.trim() ? { source: form.source.trim() } : {}),
      ...(form.description.trim() ? { description: form.description.trim() } : {}),
      ...(form.deadline ? { deadlineDate: form.deadline } : {})
    };
    const sig = JSON.stringify(payload);
    if (createOrderSigRef.current !== sig) {
      createOrderSigRef.current = sig;
      createOrderKeyRef.current = crypto.randomUUID();
    }

    setBusy(true);
    try {
      let created = await api.createOrder(payload, createOrderKeyRef.current);
      let workflowUnpublished = false;
      if (form.workflowId && created.etag && hasPerm('orders.stages.manage')) {
        try {
          const versionsRes = await api.listWorkflowVersions(form.workflowId);
          const latestVersion = [...versionsRes.data].sort((a, b) => b.version - a.version)[0];
          if (latestVersion) {
            created = await api.applyWorkflowVersion(created.data.id, form.workflowId, latestVersion.id, created.etag);
          } else {
            workflowUnpublished = true;
          }
        } catch {}
      }
      createOrderSigRef.current = '';
      createOrderKeyRef.current = crypto.randomUUID();
      setCreateOpen(false);
      setFormErrors({});
      setForm((old) => ({ ...old, number: '', title: '', source: '', description: '', deadline: '' }));
      if (workflowUnpublished) {
        showMessage(
          `Заказ ${created.data.number} создан, но выбранный шаблон не имеет опубликованной версии. Опубликуйте его в «Настройка этапов».`,
          'info'
        );
      } else {
        showMessage(`Заказ ${created.data.number} создан.`, 'success');
      }
      setQuery('');
      setArchiveFilter('active');
      setOrdersPage(1);
      await loadOrders({ q: '', page: 1, archive: 'active' });
      setSelected(created.data);
      setSelectedEtag(created.etag);
      setDetailOpen(true);
    } catch (error) {
      if (error instanceof ApiError && error.details?.length) {
        const mapped: Record<string, string> = {};
        for (const d of error.details) {
          if (d.field) {
            const key = d.field.replace(/^body\./, '');
            mapped[key] = d.reason;
          }
        }
        setFormErrors(mapped);
      }
      reportError(error);
    } finally {
      setBusy(false);
    }
  }

  const updateTransfer = useCallback((id: string, patch: Partial<TransferItem>) => {
    transfersRef.current = transfersRef.current.map((t) => (t.id === id ? { ...t, ...patch } : t));
    setTransfers(transfersRef.current);
  }, []);

  const runTransferRef = useRef<(item: TransferItem) => Promise<void>>(async () => {});

  const pumpQueue = useCallback(() => {
    if (activeTransferIdRef.current) return;
    const next = transfersRef.current.find((t) => t.state === 'queued');
    if (!next) return;
    activeTransferIdRef.current = next.id;
    void runTransferRef.current(next);
  }, []);

  const runTransfer = useCallback(
    async (item: TransferItem) => {
      pausedTransfersRef.current.delete(item.id);
      cancelledTransfersRef.current.delete(item.id);
      const controller = new AbortController();
      abortControllersRef.current.set(item.id, controller);
      updateTransfer(item.id, { state: 'uploading', error: undefined });
      let uploadId = item.uploadId;
      let offset = item.uploaded;
      let totalSize = item.size;
      try {
        let maxChunkSize = 1048576;

        if (!uploadId) {
          let sha256: string;
          let size: number;
          let mediaType = 'application/octet-stream';
          if (item.localPath && window.daDesktop) {
            const info = await window.daDesktop.hashFile(item.localPath);
            sha256 = info.sha256;
            size = info.size;
          } else if (item.browserFile) {
            sha256 = await sha256Blob(item.browserFile);
            size = item.browserFile.size;
            mediaType = item.browserFile.type || mediaType;
          } else {
            throw new Error('Источник файла недоступен.');
          }
          if (size < MIN_FILE_SIZE || size > MAX_FILE_SIZE) {
            throw new Error('Допустимый размер файла — от 5 КБ до 5 ГБ.');
          }
          if (cancelledTransfersRef.current.has(item.id)) return;
          if (pausedTransfersRef.current.has(item.id)) {
            updateTransfer(item.id, { state: 'paused', uploaded: offset });
            return;
          }
          const created = await api.createUpload(
            {
              name: item.name,
              mediaType,
              size,
              sha256,
              orderId: item.orderId,
              fileId: item.fileId,
              visibility: item.visibility,
              source: item.source
            },
            item.createKey,
            controller.signal
          );
          uploadId = created.id;
          offset = created.offset;
          totalSize = size;
          maxChunkSize = created.maxChunkSize;
          updateTransfer(item.id, { uploadId, size, uploaded: offset });
        } else {
          const current = await api.getUpload(uploadId, controller.signal);
          offset = current.offset;
          totalSize = current.size;
          maxChunkSize = current.maxChunkSize;
          updateTransfer(item.id, { size: totalSize, uploaded: offset });
        }

        let consecutiveConflicts = 0;
        while (offset < totalSize) {
          if (cancelledTransfersRef.current.has(item.id)) return;
          if (pausedTransfersRef.current.has(item.id)) {
            updateTransfer(item.id, { state: 'paused', uploaded: offset });
            return;
          }
          const chunkLen = Math.min(maxChunkSize, totalSize - offset);
          let chunk: Uint8Array | Blob;
          if (item.localPath && window.daDesktop) {
            chunk = await window.daDesktop.readChunk(item.localPath, offset, chunkLen);
          } else if (item.browserFile) {
            chunk = item.browserFile.slice(offset, offset + chunkLen);
          } else {
            throw new Error('Источник файла потерян.');
          }
          try {
            const res = await api.appendUploadChunk(uploadId, offset, chunk, controller.signal);
            if (res.offset > offset) consecutiveConflicts = 0;
            offset = res.offset;
            updateTransfer(item.id, { uploaded: offset });
          } catch (chunkErr) {
            if (chunkErr instanceof ApiError && chunkErr.status === 409 && chunkErr.uploadOffset !== undefined) {
              consecutiveConflicts += 1;
              if (consecutiveConflicts > 5) {
                throw new Error('Повторяющийся конфликт смещения при загрузке файла.');
              }
              offset = chunkErr.uploadOffset;
              updateTransfer(item.id, { uploaded: offset });
            } else {
              throw chunkErr;
            }
          }
        }

        if (cancelledTransfersRef.current.has(item.id)) return;
        if (pausedTransfersRef.current.has(item.id)) {
          updateTransfer(item.id, { state: 'paused', uploaded: offset });
          return;
        }
        await api.completeUpload(uploadId, item.completeKey, controller.signal);
        updateTransfer(item.id, { state: 'done', uploaded: totalSize });
        showMessage(`Файл «${item.name}» загружен и проверен по SHA-256.`, 'success');
        void loadFiles();
        void loadIncoming();
      } catch (error) {
        if (cancelledTransfersRef.current.has(item.id)) return;
        if (pausedTransfersRef.current.has(item.id)) {
          updateTransfer(item.id, { state: 'paused', uploaded: offset, error: undefined });
          return;
        }
        const msg = error instanceof Error ? error.message : 'Ошибка передачи файла.';
        updateTransfer(item.id, { state: 'error', error: msg });
        reportError(error);
      } finally {
        abortControllersRef.current.delete(item.id);
        if (activeTransferIdRef.current === item.id) {
          activeTransferIdRef.current = null;
        }
        pumpQueue();
      }
    },
    [api, loadFiles, loadIncoming, pumpQueue, reportError, showMessage, updateTransfer]
  );

  runTransferRef.current = runTransfer;

  const enqueueItems = useCallback(
    (items: TransferItem[]) => {
      if (!items.length) return;
      transfersRef.current = [...transfersRef.current, ...items];
      setTransfers(transfersRef.current);
      pumpQueue();
    },
    [pumpQueue]
  );

  const enqueueBrowserFiles = useCallback(
    (
      picked: File[],
      opts: { orderId: string | null; fileId: string | null; visibility: Visibility; source: MaterialSource }
    ) => {
      if (window.daDesktop) {
        void window.daDesktop
          .registerDroppedFiles(picked)
          .then((registered) => {
            const batch: TransferItem[] = [];
            for (const f of registered) {
              if (f.size < MIN_FILE_SIZE || f.size > MAX_FILE_SIZE) {
                showMessage(`Файл «${f.name}» вне допустимого диапазона (от 5 КБ до 5 ГБ).`, 'error');
                continue;
              }
              batch.push({
                id: crypto.randomUUID(),
                createKey: crypto.randomUUID(),
                completeKey: crypto.randomUUID(),
                uploadId: null,
                name: f.name,
                size: f.size,
                uploaded: 0,
                state: 'queued',
                orderId: opts.orderId,
                fileId: opts.fileId,
                visibility: opts.visibility,
                source: opts.source,
                localPath: f.path
              });
            }
            enqueueItems(batch);
          })
          .catch(reportError);
        return;
      }
      const batch: TransferItem[] = [];
      for (const file of picked) {
        if (file.size < MIN_FILE_SIZE || file.size > MAX_FILE_SIZE) {
          showMessage(`Файл «${file.name}» вне допустимого диапазона (от 5 КБ до 5 ГБ).`, 'error');
          continue;
        }
        batch.push({
          id: crypto.randomUUID(),
          createKey: crypto.randomUUID(),
          completeKey: crypto.randomUUID(),
          uploadId: null,
          name: file.name,
          size: file.size,
          uploaded: 0,
          state: 'queued',
          orderId: opts.orderId,
          fileId: opts.fileId,
          visibility: opts.visibility,
          source: opts.source,
          browserFile: file
        });
      }
      enqueueItems(batch);
    },
    [enqueueItems, reportError, showMessage]
  );

  const pickFilesForUpload = useCallback(
    async (opts: { orderId: string | null; fileId: string | null; visibility: Visibility; source: MaterialSource }) => {
      if (window.daDesktop) {
        try {
          const chosen = await window.daDesktop.selectFiles();
          if (!chosen.length) return;
          const batch: TransferItem[] = [];
          for (const f of chosen) {
            if (f.size < MIN_FILE_SIZE || f.size > MAX_FILE_SIZE) {
              showMessage(`Файл «${f.name}» вне допустимого диапазона (от 5 КБ до 5 ГБ).`, 'error');
              continue;
            }
            batch.push({
              id: crypto.randomUUID(),
              createKey: crypto.randomUUID(),
              completeKey: crypto.randomUUID(),
              uploadId: null,
              name: f.name,
              size: f.size,
              uploaded: 0,
              state: 'queued',
              orderId: opts.orderId,
              fileId: opts.fileId,
              visibility: opts.visibility,
              source: opts.source,
              localPath: f.path
            });
          }
          enqueueItems(batch);
        } catch (error) {
          reportError(error);
        }
      } else {
        pendingInputOptsRef.current = opts;
        fileInputRef.current?.click();
      }
    },
    [enqueueItems, reportError, showMessage]
  );

  const uploadLocalPathAsVersion = useCallback(
    async (opened: LocalOpenedFile) => {
      if (!window.daDesktop) {
        showMessage('Отправка изменённого локального файла доступна в desktop-приложении.', 'info');
        return;
      }
      try {
        const stat = await window.daDesktop.statFile(opened.localPath);
        if (stat.size < MIN_FILE_SIZE || stat.size > MAX_FILE_SIZE) {
          showMessage('Размер изменённого файла вне диапазона от 5 КБ до 5 ГБ.', 'error');
          return;
        }
        enqueueItems([
          {
            id: crypto.randomUUID(),
            createKey: crypto.randomUUID(),
            completeKey: crypto.randomUUID(),
            uploadId: null,
            name: opened.name,
            size: stat.size,
            uploaded: 0,
            state: 'queued',
            orderId: opened.orderId,
            fileId: opened.fileId,
            visibility: opened.visibility,
            source: 'local',
            localPath: opened.localPath
          }
        ]);
      } catch (error) {
        reportError(error);
      }
    },
    [enqueueItems, reportError, showMessage]
  );

  const handlePauseTransfer = useCallback(
    (id: string) => {
      pausedTransfersRef.current.add(id);
      abortControllersRef.current.get(id)?.abort();
      updateTransfer(id, { state: 'paused', error: undefined });
    },
    [updateTransfer]
  );

  const handleResumeTransfer = useCallback(
    (id: string) => {
      pausedTransfersRef.current.delete(id);
      cancelledTransfersRef.current.delete(id);
      updateTransfer(id, { state: 'queued', error: undefined });
      pumpQueue();
    },
    [pumpQueue, updateTransfer]
  );

  const handleCancelTransfer = useCallback(
    async (id: string) => {
      cancelledTransfersRef.current.add(id);
      pausedTransfersRef.current.delete(id);
      abortControllersRef.current.get(id)?.abort();
      abortControllersRef.current.delete(id);
      const target = transfersRef.current.find((t) => t.id === id);
      transfersRef.current = transfersRef.current.filter((t) => t.id !== id);
      setTransfers(transfersRef.current);
      if (activeTransferIdRef.current === id) {
        activeTransferIdRef.current = null;
      }
      if (target?.uploadId && target.state !== 'done') {
        try {
          await api.cancelUpload(target.uploadId);
        } catch {}
      }
      pumpQueue();
    },
    [api, pumpQueue]
  );

      const handleDownloadAndOpen = useCallback(
    async (file: ApiFile, version: FileVersion, openInEditor: boolean) => {
      setBusy(true);
      try {
        if (window.daDesktop) {
          const downloaded = await window.daDesktop.downloadFile({
            url: api.getDownloadUrl(file.id, version.id),
            token: api.getToken(),
            fileId: file.id,
            versionNumber: version.number,
            fileName: version.name,
            expectedSize: version.size,
            expectedSha256: version.sha256
          });
          const stat = await window.daDesktop.statFile(downloaded.path);
          setOpenedFiles((prev) => ({
            ...prev,
            [file.id]: {
              fileId: file.id,
              versionId: version.id,
              versionNumber: version.number,
              name: version.name,
              localPath: downloaded.path,
              orderId: file.orderId,
              visibility: version.visibility,
              initialMtimeMs: stat.mtimeMs
            }
          }));
          if (openInEditor) {
            await window.daDesktop.openFile(downloaded.path);
            showMessage(`Файл «${version.name}» открыт в редакторе. После сохранения нажмите «Отправить новую версию».`, 'info');
          } else {
            await window.daDesktop.revealFile(downloaded.path);
            showMessage(`Файл «${version.name}» сохранён: ${downloaded.path}`, 'success');
          }
        } else {
          const blob = await api.downloadFileVersionBlob(file.id, version.id);
          if (blob.size !== version.size) {
            throw new Error(`Размер скачанного файла не совпадает с ожидаемым (${blob.size} вместо ${version.size} байт). Файл повреждён.`);
          }
          if (!version.sha256) {
            throw new Error('Отсутствует контрольная сумма SHA-256 версии файла.');
          }
          const actualSha256 = await sha256Blob(blob);
          if (actualSha256 !== version.sha256.toLowerCase()) {
            throw new Error('Контрольная сумма SHA-256 скачанного файла не совпадает. Файл повреждён.');
          }
          const url = URL.createObjectURL(blob);
          const a = document.createElement('a');
          a.href = url;
          a.download = version.name;
          a.click();
          URL.revokeObjectURL(url);
          showMessage(`Файл «${version.name}» скачан.`, 'success');
        }
      } catch (error) {
        reportError(error);
      } finally {
        setBusy(false);
      }
    },
    [api, reportError, showMessage]
  );

  async function openFileVersions(file: ApiFile) {
    setBusy(true);
    try {
      const [meta, list] = await Promise.all([api.getFile(file.id), api.listFileVersions(file.id)]);
      setFileVersionsTarget(meta.data);
      setFileVersionsEtag(meta.etag);
      setFileVersions(list.data);
    } catch (error) {
      reportError(error);
    } finally {
      setBusy(false);
    }
  }

  async function restoreFileVersion(fileId: string, versionId: string) {
    if (!fileVersionsEtag) return;
    setBusy(true);
    try {
      await api.restoreFileVersion(fileId, versionId, fileVersionsEtag);
      showMessage('Версия восстановлена как текущая.', 'success');
      await loadFiles();
      if (fileVersionsTarget) await openFileVersions(fileVersionsTarget);
    } catch (error) {
      reportError(error);
    } finally {
      setBusy(false);
    }
  }

  async function confirmDeleteFile() {
    if (!deleteFileTarget) return;
    setBusy(true);
    try {
      const meta = await api.getFile(deleteFileTarget.id);
      if (!meta.etag) throw new Error('Отсутствует ETag файла.');
      await api.deleteFile(deleteFileTarget.id, meta.etag);
      setDeleteFileTarget(null);
      if (fileVersionsTarget?.id === deleteFileTarget.id) setFileVersionsTarget(null);
      showMessage('Файл перенесён в удалённые.', 'success');
      await loadFiles();
    } catch (error) {
      reportError(error);
    } finally {
      setBusy(false);
    }
  }

  async function handleRestoreDeletedFile(file: ApiFile) {
    setBusy(true);
    try {
      const meta = await api.getFile(file.id);
      if (!meta.etag) throw new Error('Отсутствует ETag файла.');
      await api.restoreFile(file.id, meta.etag);
      showMessage(`Файл «${file.currentVersion.name}» восстановлен.`, 'success');
      await loadFiles();
    } catch (error) {
      reportError(error);
    } finally {
      setBusy(false);
    }
  }

  async function handleAssignIncoming(item: IntakeItem) {
    const targetOrderId = assignMap[item.id];
    if (!targetOrderId) {
      showMessage('Выберите заказ для привязки материала.', 'error');
      return;
    }
    setBusy(true);
    try {
      const fresh = await api.getIncoming(item.id);
      if (!fresh.etag) throw new Error('Отсутствует ETag входящего материала.');
      const assigned = await api.assignIncoming(item.id, targetOrderId, fresh.etag);
      if (assigned.data.orderId !== targetOrderId) {
        throw new Error('Сервер не подтвердил привязку входящего материала к выбранному заказу.');
      }
      showMessage('Входящий материал привязан к заказу.', 'success');
      await loadIncoming();
      await loadFiles();
    } catch (error) {
      reportError(error);
    } finally {
      setBusy(false);
    }
  }

  const activeWorkflows = useMemo(() => workflows.filter((w) => !w.archived), [workflows]);
  const totalOrderPages = Math.max(1, Math.ceil(totalOrders / 20));
  const totalAuditPages = Math.max(1, Math.ceil(auditTotal / 50));
  const initials = (session?.user.displayName || 'СИ').slice(0, 2).toUpperCase();

  if (authRequired) {
    return (
      <div className="auth-screen">
        <form className="auth-card" onSubmit={doLogin} noValidate>
          <div className="auth-brand">
            <BrandMark />
          </div>
          <h1>Вход</h1>

          <div className="field-col">
            <label htmlFor="auth-server">Адрес сервера *</label>
            <div className="inline-input-row">
              <input
                id="auth-server"
                className={authErrors.server ? 'input-error' : ''}
                value={server}
                onChange={(e) => {
                  setServer(e.target.value);
                  setAuthErrors((prev) => ({ ...prev, server: undefined }));
                }}
                placeholder="https://server.da.local"
                aria-invalid={Boolean(authErrors.server)}
                required
              />
              <button type="button" className="btn secondary" onClick={() => void checkConnection(server)} disabled={busy}>
                <Server size={16} strokeWidth={1.75} />
                Проверить
              </button>
            </div>
            {authErrors.server && <span className="field-error">{authErrors.server}</span>}
          </div>

          <div className="field-col">
            <label htmlFor="login">Логин *</label>
            <input
              id="login"
              className={authErrors.login ? 'input-error' : ''}
              value={login}
              onChange={(e) => {
                setLogin(e.target.value);
                setAuthErrors((prev) => ({ ...prev, login: undefined }));
              }}
              aria-invalid={Boolean(authErrors.login)}
              required
              autoComplete="username"
            />
            {authErrors.login && <span className="field-error">{authErrors.login}</span>}
          </div>

          <div className="field-col">
            <label htmlFor="password">Пароль *</label>
            <div className="password-field">
              <input
                id="password"
                type={showPassword ? 'text' : 'password'}
                className={authErrors.password ? 'input-error' : ''}
                value={password}
                onChange={(e) => {
                  setPassword(e.target.value);
                  setAuthErrors((prev) => ({ ...prev, password: undefined }));
                }}
                aria-invalid={Boolean(authErrors.password)}
                required
                autoComplete="current-password"
              />
              <button
                type="button"
                className="icon-btn"
                aria-label={showPassword ? 'Скрыть пароль' : 'Показать пароль'}
                onClick={() => setShowPassword((v) => !v)}
              >
                {showPassword ? <EyeOff size={16} strokeWidth={1.75} /> : <Eye size={16} strokeWidth={1.75} />}
              </button>
            </div>
            {authErrors.password && <span className="field-error">{authErrors.password}</span>}
          </div>

          <button type="submit" className="btn primary auth-submit" disabled={busy}>
            <LogIn size={16} strokeWidth={1.75} />
            {busy ? 'Вход…' : 'Войти'}
          </button>

          {notice && (
            <div className={`auth-notice auth-notice--${notice.tone}`} role="alert">
              {notice.text}
            </div>
          )}
        </form>
      </div>
    );
  }

  return (
    <div className="shell">
      <input
        ref={fileInputRef}
        type="file"
        multiple
        hidden
        onChange={(e) => {
          const picked = Array.from(e.target.files || []);
          if (picked.length) enqueueBrowserFiles(picked, pendingInputOptsRef.current);
          e.target.value = '';
        }}
      />

      <aside className={`sidebar ${sidebarCollapsed ? 'collapsed' : ''}`}>
        <div className="brand">
          <BrandMark compact={sidebarCollapsed} />
          <button
            type="button"
            className="icon-btn collapse-btn"
            aria-label={sidebarCollapsed ? 'Развернуть меню' : 'Свернуть меню'}
            title={sidebarCollapsed ? 'Развернуть меню' : 'Свернуть меню'}
            onClick={() => setSidebarCollapsed((v) => !v)}
          >
            {sidebarCollapsed ? <PanelLeftOpen size={18} strokeWidth={1.75} /> : <PanelLeftClose size={18} strokeWidth={1.75} />}
          </button>
        </div>

        <nav aria-label="Основная навигация">
          {NAV_ITEMS.filter((item) => hasPerm(item.perm)).map(({ id, label, icon: Icon }) => (
            <button
              type="button"
              key={id}
              title={label}
              aria-label={label}
              onClick={() => {
                setSection(id);
                setNotice(null);
              }}
              className={`nav-item ${section === id ? 'active' : ''}`}
            >
              <Icon size={20} strokeWidth={1.75} />
              {!sidebarCollapsed && <span>{label}</span>}
            </button>
          ))}
        </nav>

        <div className="side-bottom">
          <div className="profile" title={session?.user.displayName || 'Сотрудник'}>
            <div className="avatar">{initials}</div>
            {!sidebarCollapsed && (
              <div>
                <b>{session?.user.displayName || 'Сотрудник'}</b>
                <small>{session?.user.login || 'Пользователь'}</small>
              </div>
            )}
          </div>
        </div>
      </aside>

      <main>
        <header className="topbar">
          <div className="topbar-title">{TITLES[section]}</div>
          <div className="top-actions">
            <span className={`connection ${online ? 'good' : ''}`}>
              {online ? <Wifi size={16} strokeWidth={1.75} /> : <WifiOff size={16} strokeWidth={1.75} />}
              {online ? 'В сети' : 'Нет подключения'}
            </span>
            <span className="topbar-user">{session?.user.displayName || 'Сотрудник'}</span>
            <button type="button" className="icon-btn" aria-label="Выйти" title="Выйти" onClick={() => void doLogout()}>
              <LogOut size={16} strokeWidth={1.75} />
            </button>
          </div>
        </header>

        <div className="content">
          <div className="page-title">
            <h1>{TITLES[section]}</h1>
            <div className="page-actions">
              {section === 'orders' && hasPerm('workflows.read') && (
                <button type="button" className="btn secondary" onClick={() => setWorkflowsOpen(true)}>
                  <SlidersHorizontal size={16} strokeWidth={1.75} />
                  Настройка этапов
                </button>
              )}
              {section === 'orders' && hasPerm('orders.write') && (
                <button
                  type="button"
                  className="btn primary"
                  onClick={() => {
                    setFormErrors({});
                    setCreateOpen(true);
                    void loadWorkflows();
                  }}
                >
                  <Plus size={16} strokeWidth={1.75} />
                  Создать заказ
                </button>
              )}
              {section === 'files' && hasPerm('files.upload') && (
                <button
                  type="button"
                  className="btn primary"
                  onClick={() =>
                    void pickFilesForUpload({
                      orderId: uploadTargetOrderId || null,
                      fileId: null,
                      visibility: uploadVisibility,
                      source: 'local'
                    })
                  }
                >
                  <Upload size={16} strokeWidth={1.75} />
                  Загрузить файл
                </button>
              )}
              {section === 'incoming' && hasPerm('files.upload') && (
                <button
                  type="button"
                  className="btn primary"
                  onClick={() =>
                    void pickFilesForUpload({
                      orderId: null,
                      fileId: null,
                      visibility: 'internal',
                      source: 'local'
                    })
                  }
                >
                  <Upload size={16} strokeWidth={1.75} />
                  Загрузить файл
                </button>
              )}
            </div>
          </div>

          {notice && (
            <div className={`notice notice--${notice.tone}`} role={notice.tone === 'error' ? 'alert' : 'status'}>
              {notice.tone === 'success' ? (
                <CheckCircle2 size={16} strokeWidth={1.75} />
              ) : (
                <AlertCircle size={16} strokeWidth={1.75} />
              )}
              <span>{notice.text}</span>
              <button type="button" className="notice-close" onClick={() => setNotice(null)} aria-label="Скрыть сообщение">
                <X size={16} strokeWidth={1.75} />
              </button>
            </div>
          )}

          <TransferPanel
            transfers={transfers}
            onPause={handlePauseTransfer}
            onResume={handleResumeTransfer}
            onCancel={(id) => void handleCancelTransfer(id)}
            onClearDone={() => {
              transfersRef.current = transfersRef.current.filter((t) => t.state !== 'done');
              setTransfers(transfersRef.current);
            }}
          />

          {section === 'orders' && (
            <section className="panel">
              <div className="panel-head">
                <div className="segmented" role="group" aria-label="Фильтр заказов">
                  <button
                    type="button"
                    className={`seg-btn ${archiveFilter === 'active' ? 'active' : ''}`}
                    onClick={() => {
                      setArchiveFilter('active');
                      setOrdersPage(1);
                    }}
                  >
                    Активные
                  </button>
                  <button
                    type="button"
                    className={`seg-btn ${archiveFilter === 'archived' ? 'active' : ''}`}
                    onClick={() => {
                      setArchiveFilter('archived');
                      setOrdersPage(1);
                    }}
                  >
                    Архив
                  </button>
                  <button
                    type="button"
                    className={`seg-btn ${archiveFilter === 'all' ? 'active' : ''}`}
                    onClick={() => {
                      setArchiveFilter('all');
                      setOrdersPage(1);
                    }}
                  >
                    Все
                  </button>
                </div>

                <div className="tools">
                  <div className="search">
                    <Search size={16} strokeWidth={1.75} />
                    <input
                      aria-label="Поиск заказов"
                      placeholder="Поиск по номеру или названию"
                      value={query}
                      onChange={(e) => {
                        setQuery(e.target.value);
                        setOrdersPage(1);
                      }}
                    />
                  </div>
                  <select
                    aria-label="Сортировка заказов"
                    value={`${sortBy}:${sortOrder}`}
                    onChange={(e) => {
                      const [field, dir] = e.target.value.split(':') as ['createdAt' | 'deadline' | 'number', 'asc' | 'desc'];
                      setSortBy(field);
                      setSortOrder(dir);
                      setOrdersPage(1);
                    }}
                  >
                    <option value="createdAt:desc">Новые сверху</option>
                    <option value="deadline:asc">По сроку</option>
                    <option value="number:asc">По номеру</option>
                  </select>
                  <button type="button" className="btn secondary" onClick={() => void loadOrders()} disabled={busy}>
                    <RefreshCw size={16} strokeWidth={1.75} />
                    Обновить
                  </button>
                </div>
              </div>

              <div className="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>Заказ</th>
                      <th>Статус</th>
                      <th>Срок</th>
                      <th>Обновлён</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {orders.map((order) => (
                      <tr
                        key={order.id}
                        className={selected?.id === order.id ? 'selected-row' : ''}
                        onClick={() => void openOrder(order)}
                      >
                        <td>
                          <div className="order">
                            <b>{order.title}</b>
                            <span>{order.number}</span>
                          </div>
                        </td>
                        <td>
                          <Status value={order.archived ? 'Архив' : order.externalStatus} />
                        </td>
                        <td>
                          <span className="date">
                            <CalendarDays size={16} strokeWidth={1.75} />
                            {formatDate(order.deadlineDate || order.deadline)}
                          </span>
                        </td>
                        <td>{formatDateTime(order.updatedAt)}</td>
                        <td>
                          <button
                            type="button"
                            className="icon-btn"
                            aria-label={`Открыть ${order.number}`}
                            onClick={(e) => {
                              e.stopPropagation();
                              void openOrder(order);
                            }}
                          >
                            <FolderOpen size={16} strokeWidth={1.75} />
                          </button>
                        </td>
                      </tr>
                    ))}
                    {orders.length === 0 && (
                      <tr>
                        <td colSpan={5}>
                          {ordersError ? (
                            <div className="empty" role="alert">
                              <AlertCircle size={24} strokeWidth={1.75} />
                              <b>Не удалось загрузить заказы</b>
                              <span>{ordersError}</span>
                              <button type="button" className="btn secondary" onClick={() => void loadOrders()}>
                                Повторить
                              </button>
                            </div>
                          ) : (
                            <div className="empty">
                              <FolderOpen size={24} strokeWidth={1.75} />
                              <b>{busy ? 'Загрузка…' : archiveFilter === 'archived' ? 'В архиве заказов нет' : 'Заказы не найдены'}</b>
                              <span>
                                {query
                                  ? 'Измените поисковый запрос.'
                                  : archiveFilter === 'archived'
                                    ? 'Архивированные заказы появятся в этом разделе.'
                                    : 'Создайте первый заказ или проверьте подключение к серверу.'}
                              </span>
                            </div>
                          )}
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>

              <div className="panel-foot">
                <span>
                  Показано {orders.length} из {totalOrders} · Страница {ordersPage} из {totalOrderPages}
                </span>
                <div className="pager">
                  <button
                    type="button"
                    className="btn secondary"
                    disabled={ordersPage <= 1 || busy}
                    onClick={() => setOrdersPage((p) => Math.max(1, p - 1))}
                  >
                    <ChevronLeft size={16} strokeWidth={1.75} />
                    Назад
                  </button>
                  <button
                    type="button"
                    className="btn secondary"
                    disabled={ordersPage >= totalOrderPages || busy}
                    onClick={() => setOrdersPage((p) => Math.min(totalOrderPages, p + 1))}
                  >
                    Вперёд
                    <ChevronRight size={16} strokeWidth={1.75} />
                  </button>
                </div>
              </div>
            </section>
          )}

          {section === 'files' && (
            <section className="panel">
              <div className="panel-head">
                <div className="segmented" role="group" aria-label="Фильтр файлов">
                  <button
                    type="button"
                    className={`seg-btn ${!filesDeletedFilter ? 'active' : ''}`}
                    onClick={() => setFilesDeletedFilter(false)}
                  >
                    Активные
                  </button>
                  <button
                    type="button"
                    className={`seg-btn ${filesDeletedFilter ? 'active' : ''}`}
                    onClick={() => setFilesDeletedFilter(true)}
                  >
                    Удалённые
                  </button>
                </div>
                <button type="button" className="btn secondary" onClick={() => void loadFiles()} disabled={busy}>
                  <RefreshCw size={16} strokeWidth={1.75} />
                  Обновить
                </button>
              </div>

              {!filesDeletedFilter && hasPerm('files.upload') && (
                <div
                  className={`dropzone section-dropzone ${fileDragActive ? 'active' : ''}`}
                  onDragOver={(e) => {
                    e.preventDefault();
                    setFileDragActive(true);
                  }}
                  onDragLeave={() => setFileDragActive(false)}
                  onDrop={(e) => {
                    e.preventDefault();
                    setFileDragActive(false);
                    const dropped = Array.from(e.dataTransfer.files);
                    if (dropped.length) {
                      enqueueBrowserFiles(dropped, {
                        orderId: uploadTargetOrderId || null,
                        fileId: null,
                        visibility: uploadVisibility,
                        source: 'local'
                      });
                    }
                  }}
                >
                  <div className="dropzone-controls">
                    <select aria-label="Заказ для загрузки" value={uploadTargetOrderId} onChange={(e) => setUploadTargetOrderId(e.target.value)}>
                      <option value="">Без заказа (во входящие)</option>
                      {orders
                        .filter((o) => !o.archived)
                        .map((o) => (
                          <option key={o.id} value={o.id}>
                            {o.number} · {o.title}
                          </option>
                        ))}
                    </select>
                    <select aria-label="Доступ к файлу" value={uploadVisibility} onChange={(e) => setUploadVisibility(e.target.value as Visibility)}>
                      <option value="internal">Только сотрудники</option>
                      <option value="external">Виден клиенту</option>
                    </select>
                    <button
                      type="button"
                      className="btn secondary"
                      onClick={() =>
                        void pickFilesForUpload({
                          orderId: uploadTargetOrderId || null,
                          fileId: null,
                          visibility: uploadVisibility,
                          source: 'local'
                        })
                      }
                    >
                      <FolderOpen size={16} strokeWidth={1.75} />
                      Выбрать файл
                    </button>
                  </div>
                  <small>Перетащите макеты и материалы сюда (CDR, PSD, AI, PDF и другие, от 5 КБ до 5 ГБ)</small>
                </div>
              )}

              {filesError ? (
                <div className="empty large" role="alert">
                  <AlertCircle size={24} strokeWidth={1.75} />
                  <b>Не удалось загрузить файлы</b>
                  <span>{filesError}</span>
                  <button type="button" className="btn secondary" onClick={() => void loadFiles()}>
                    Повторить
                  </button>
                </div>
              ) : files.length ? (
                <div className="data-list">
                  {files.map((file) => {
                    const opened = openedFiles[file.id];
                    return (
                      <div className="file-card" key={file.id}>
                        <div className="file-card-main">
                          <FileText size={18} strokeWidth={1.75} />
                          <div>
                            <b>{file.currentVersion.name}</b>
                            <small>
                              {fileFormatLabel(file.currentVersion.name, file.currentVersion.mediaType)} · Версия{' '}
                              {file.currentVersion.number} · {formatBytes(file.currentVersion.size)} · Автор:{' '}
                              {file.currentVersion.authorId ? `${file.currentVersion.authorId.slice(0, 8)}…` : 'Система'} ·{' '}
                              {visibilityLabel(file.currentVersion.visibility)} · {formatDateTime(file.currentVersion.createdAt)}
                            </small>
                          </div>
                        </div>
                        <div className="file-card-actions">
                          {!file.deleted ? (
                            <>
                              <button
                                type="button"
                                className="btn secondary"
                                onClick={() => void handleDownloadAndOpen(file, file.currentVersion, false)}
                              >
                                <Download size={16} strokeWidth={1.75} />
                                Скачать
                              </button>
                              <button
                                type="button"
                                className="btn secondary"
                                onClick={() => void handleDownloadAndOpen(file, file.currentVersion, true)}
                              >
                                <ExternalLink size={16} strokeWidth={1.75} />
                                В редакторе
                              </button>
                              {opened && hasPerm('files.upload') && (
                                <button
                                  type="button"
                                  className="btn primary"
                                  onClick={() => void uploadLocalPathAsVersion(opened)}
                                >
                                  <Upload size={16} strokeWidth={1.75} />
                                  Отправить новую версию
                                </button>
                              )}
                              {hasPerm('files.upload') && (
                                <button
                                  type="button"
                                  className="btn secondary"
                                  onClick={() =>
                                    void pickFilesForUpload({
                                      orderId: file.orderId,
                                      fileId: file.id,
                                      visibility: file.currentVersion.visibility,
                                      source: 'local'
                                    })
                                  }
                                >
                                  <Plus size={16} strokeWidth={1.75} />
                                  Новая версия
                                </button>
                              )}
                              <button type="button" className="btn secondary" onClick={() => void openFileVersions(file)}>
                                Версии
                              </button>
                              {hasPerm('files.manage') && (
                                <button
                                  type="button"
                                  className="icon-btn"
                                  aria-label={`Удалить ${file.currentVersion.name}`}
                                  onClick={() => setDeleteFileTarget(file)}
                                >
                                  <Trash2 size={16} strokeWidth={1.75} />
                                </button>
                              )}
                            </>
                          ) : (
                            hasPerm('files.manage') && (
                              <button
                                type="button"
                                className="btn primary"
                                onClick={() => void handleRestoreDeletedFile(file)}
                                disabled={busy}
                              >
                                <RotateCcw size={16} strokeWidth={1.75} />
                                Восстановить
                              </button>
                            )
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              ) : (
                <div className="empty large">
                  <Files size={24} strokeWidth={1.75} />
                  <b>{filesDeletedFilter ? 'Удалённых файлов нет' : 'Файлов пока нет'}</b>
                  <span>Загрузите макет перетаскиванием или кнопкой выше.</span>
                </div>
              )}

              {fileVersionsTarget && (
                <div className="versions-box section-versions">
                  <div className="versions-head">
                    <b>Версии: {fileVersionsTarget.currentVersion.name}</b>
                    <button type="button" className="icon-btn" aria-label="Закрыть версии" onClick={() => setFileVersionsTarget(null)}>
                      <X size={16} strokeWidth={1.75} />
                    </button>
                  </div>
                  <div className="data-list compact-list">
                    {fileVersions.map((ver) => {
                      const isActive = ver.id === fileVersionsTarget.currentVersion.id;
                      return (
                        <div className="version-row" key={ver.id}>
                          <div>
                            <b>
                              Версия {ver.number} {isActive ? '(текущая)' : ''}
                            </b>
                            <small>
                              {ver.name} · {formatBytes(ver.size)} · {formatDateTime(ver.createdAt)}
                            </small>
                          </div>
                          <div className="file-card-actions">
                            <button
                              type="button"
                              className="btn secondary"
                              onClick={() => void handleDownloadAndOpen(fileVersionsTarget, ver, false)}
                            >
                              <Download size={16} strokeWidth={1.75} />
                              Скачать
                            </button>
                            {!isActive && hasPerm('files.manage') && (
                              <button
                                type="button"
                                className="btn secondary"
                                onClick={() => void restoreFileVersion(fileVersionsTarget.id, ver.id)}
                                disabled={busy}
                              >
                                <RotateCcw size={16} strokeWidth={1.75} />
                                Восстановить
                              </button>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}
            </section>
          )}

          {section === 'incoming' && (
            <section className="panel">
              <div className="panel-head">
                <div className="segmented" role="group" aria-label="Фильтр входящих">
                  <button
                    type="button"
                    className={`seg-btn ${incomingOnlyUnassigned ? 'active' : ''}`}
                    onClick={() => setIncomingOnlyUnassigned(true)}
                  >
                    Неназначенные
                  </button>
                  <button
                    type="button"
                    className={`seg-btn ${!incomingOnlyUnassigned ? 'active' : ''}`}
                    onClick={() => setIncomingOnlyUnassigned(false)}
                  >
                    Все
                  </button>
                </div>
                <button type="button" className="btn secondary" onClick={() => void loadIncoming()} disabled={busy}>
                  <RefreshCw size={16} strokeWidth={1.75} />
                  Обновить
                </button>
              </div>

              {incomingError ? (
                <div className="empty large" role="alert">
                  <AlertCircle size={24} strokeWidth={1.75} />
                  <b>Не удалось загрузить входящие материалы</b>
                  <span>{incomingError}</span>
                  <button type="button" className="btn secondary" onClick={() => void loadIncoming()}>
                    Повторить
                  </button>
                </div>
              ) : incoming.length ? (
                <div className="data-list">
                  {incoming.map((item) => {
                    const linkedFile = incomingFilesMap[item.fileId];
                    return (
                      <div className="file-card" key={item.id}>
                        <div className="file-card-main">
                          <Inbox size={18} strokeWidth={1.75} />
                          <div>
                            <b>{linkedFile?.currentVersion.name || `Файл ${item.fileId}`}</b>
                            <small>
                              {linkedFile ? `${formatBytes(linkedFile.currentVersion.size)} · ` : ''}
                              Получен: {formatDateTime(item.receivedAt)}
                              {item.orderId ? ' · Привязан к заказу' : ' · Не привязан к заказу'}
                            </small>
                          </div>
                        </div>
                        {!item.orderId && hasPerm('intake.manage') && (
                          <div className="file-card-actions">
                            <select
                              aria-label={`Выбор заказа для ${item.id}`}
                              value={assignMap[item.id] || ''}
                              onChange={(e) => setAssignMap((prev) => ({ ...prev, [item.id]: e.target.value }))}
                            >
                              <option value="">Выберите заказ…</option>
                              {orders
                                .filter((o) => !o.archived)
                                .map((o) => (
                                  <option key={o.id} value={o.id}>
                                    {o.number} · {o.title}
                                  </option>
                                ))}
                            </select>
                            <button
                              type="button"
                              className="btn primary"
                              disabled={busy || !assignMap[item.id]}
                              onClick={() => void handleAssignIncoming(item)}
                            >
                              <Link2 size={16} strokeWidth={1.75} />
                              Привязать
                            </button>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              ) : (
                <div className="empty large">
                  <Inbox size={24} strokeWidth={1.75} />
                  <b>Входящих материалов нет</b>
                  <span>Загрузите файл без заказа или дождитесь поступления новых материалов.</span>
                </div>
              )}
            </section>
          )}

          {section === 'journal' && (
            <section className="panel">
              <div className="panel-head">
                <div className="tools">
                  <select
                    aria-label="Тип объекта"
                    value={auditTypeFilter}
                    onChange={(e) => {
                      setAuditTypeFilter(e.target.value);
                      setAuditPage(1);
                    }}
                  >
                    <option value="">Все объекты</option>
                    <option value="order">Заказы</option>
                    <option value="file">Файлы</option>
                    <option value="version">Версии</option>
                    <option value="intake">Входящие</option>
                    <option value="workflow">Этапы</option>
                    <option value="comment">Комментарии</option>
                    <option value="user">Пользователи</option>
                  </select>
                  <select
                    aria-label="Результат действия"
                    value={auditResultFilter}
                    onChange={(e) => {
                      setAuditResultFilter(e.target.value);
                      setAuditPage(1);
                    }}
                  >
                    <option value="">Любой результат</option>
                    <option value="success">Успешно</option>
                    <option value="failure">Ошибка</option>
                  </select>
                </div>
                <button type="button" className="btn secondary" onClick={() => void loadAudit()} disabled={busy}>
                  <RefreshCw size={16} strokeWidth={1.75} />
                  Обновить
                </button>
              </div>

              {auditError ? (
                <div className="empty large" role="alert">
                  <AlertCircle size={24} strokeWidth={1.75} />
                  <b>Не удалось загрузить журнал событий</b>
                  <span>{auditError}</span>
                  <button type="button" className="btn secondary" onClick={() => void loadAudit()}>
                    Повторить
                  </button>
                </div>
              ) : audit.length ? (
                <div className="table-scroll">
                  <table>
                    <thead>
                      <tr>
                        <th>Дата и время</th>
                        <th>Исполнитель</th>
                        <th>Действие</th>
                        <th>Объект</th>
                        <th>Результат</th>
                      </tr>
                    </thead>
                    <tbody>
                      {audit.map((item) => (
                        <tr key={item.id}>
                          <td>{formatDateTime(item.createdAt)}</td>
                          <td className="mono-cell">{item.actorId ? `${item.actorId.slice(0, 8)}…` : 'Система'}</td>
                          <td>
                            <b>{item.action}</b>
                          </td>
                          <td>
                            {item.objectType} {item.objectId ? `· ${item.objectId.slice(0, 8)}…` : ''}
                          </td>
                          <td>
                            <span className={`status status--${item.result === 'success' ? 'success' : 'error'}`}>
                              <i />
                              {item.result === 'success' ? 'Успешно' : 'Ошибка'}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="empty large">
                  <History size={24} strokeWidth={1.75} />
                  <b>Записей пока нет</b>
                </div>
              )}

              <div className="panel-foot">
                <span>
                  Всего записей: {auditTotal} · Страница {auditPage} из {totalAuditPages}
                </span>
                <div className="pager">
                  <button
                    type="button"
                    className="btn secondary"
                    disabled={auditPage <= 1 || busy}
                    onClick={() => setAuditPage((p) => Math.max(1, p - 1))}
                  >
                    <ChevronLeft size={16} strokeWidth={1.75} />
                    Назад
                  </button>
                  <button
                    type="button"
                    className="btn secondary"
                    disabled={auditPage >= totalAuditPages || busy}
                    onClick={() => setAuditPage((p) => Math.min(totalAuditPages, p + 1))}
                  >
                    Вперёд
                    <ChevronRight size={16} strokeWidth={1.75} />
                  </button>
                </div>
              </div>
            </section>
          )}

          {section === 'settings' && (
            <section className="panel settings">
              <h2>Подключение к серверу</h2>
              <p>Укажите адрес локального сервера типографии (LAN) или защищённого удалённого сервера (HTTPS).</p>

              <div className="field-col">
                <label htmlFor="server">Адрес сервера *</label>
                <input id="server" value={server} onChange={(e) => setServer(e.target.value)} />
              </div>

              <div className="setting-actions">
                <button
                  type="button"
                  className="btn primary"
                  onClick={() => {
                    try {
                      const { normalized, changed } = applyServerAddress(server);
                      if (changed) {
                        showMessage('Адрес сервера изменён. Сессия сброшена — выполните вход на новом сервере.', 'info');
                      }
                      void checkConnection(normalized);
                    } catch (error) {
                      reportError(error);
                    }
                  }}
                  disabled={busy}
                >
                  Сохранить и проверить
                </button>
                <span className={`status status--${online ? 'success' : 'neutral'}`}>
                  <i />
                  {online ? 'В сети' : 'Нет подключения'}
                </span>
              </div>

              <div className="info-box">
                <b>Учётная запись</b>
                <span>
                  {session?.user.displayName} ({session?.user.login})
                </span>
                <small>Тип: {session?.user.kind} · Разрешений: {permissions.length}</small>
              </div>
            </section>
          )}
        </div>
      </main>

      {createOpen && (
        <div
          className="modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="create-order-title"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget && !busy) setCreateOpen(false);
          }}
        >
          <form className="modal" ref={createModalRef} onSubmit={handleCreateOrder} noValidate>
            <div className="modal-head">
              <div>
                <h2 id="create-order-title">Создать заказ</h2>
                <p>Заполните параметры нового заказа.</p>
              </div>
              <button type="button" className="icon-btn" aria-label="Закрыть" onClick={() => setCreateOpen(false)}>
                <X size={16} strokeWidth={1.75} />
              </button>
            </div>

            <div className="field-col">
              <label htmlFor="order-title">Название *</label>
              <input
                id="order-title"
                className={formErrors.title ? 'input-error' : ''}
                value={form.title}
                onChange={(e) => {
                  setForm({ ...form, title: e.target.value });
                  setFormErrors((prev) => ({ ...prev, title: '' }));
                }}
                maxLength={256}
                aria-invalid={Boolean(formErrors.title)}
                required
              />
              {formErrors.title && <span className="field-error">{formErrors.title}</span>}
            </div>

            <div className="field-col">
              <label htmlFor="client-id">Клиент (UUID)</label>
              <input
                id="client-id"
                className={formErrors.clientId ? 'input-error' : ''}
                value={form.clientId}
                onChange={(e) => {
                  setForm({ ...form, clientId: e.target.value });
                  setFormErrors((prev) => ({ ...prev, clientId: '' }));
                }}
                aria-invalid={Boolean(formErrors.clientId)}
              />
              {formErrors.clientId && <span className="field-error">{formErrors.clientId}</span>}
            </div>

            {hasPerm('orders.stages.manage') && (
              <div className="field-col">
                <label htmlFor="workflow-id">Шаблон этапов</label>
                <select
                  id="workflow-id"
                  className={formErrors.workflowId ? 'input-error' : ''}
                  value={form.workflowId}
                  onChange={(e) => {
                    setForm({ ...form, workflowId: e.target.value });
                    setFormErrors((prev) => ({ ...prev, workflowId: '' }));
                  }}
                  aria-invalid={Boolean(formErrors.workflowId)}
                >
                  <option value="">Назначить позже</option>
                  {activeWorkflows.map((w) => (
                    <option value={w.id} key={w.id}>
                      {w.name}
                    </option>
                  ))}
                </select>
                {formErrors.workflowId && <span className="field-error">{formErrors.workflowId}</span>}
              </div>
            )}

            <div className="field-col">
              <label htmlFor="order-source">Источник обращения</label>
              <input
                id="order-source"
                value={form.source}
                onChange={(e) => setForm({ ...form, source: e.target.value })}
                placeholder="Телефон, почта, мессенджер"
                maxLength={128}
              />
            </div>

            <div className="field-col">
              <label htmlFor="deadline">Срок</label>
              <input id="deadline" type="date" value={form.deadline} onChange={(e) => setForm({ ...form, deadline: e.target.value })} />
            </div>

            <div className="field-col">
              <label htmlFor="description">Описание</label>
              <textarea
                id="description"
                value={form.description}
                onChange={(e) => setForm({ ...form, description: e.target.value })}
                maxLength={10000}
              />
            </div>

            <div className="modal-actions">
              <button type="button" className="btn secondary" onClick={() => setCreateOpen(false)}>
                Отмена
              </button>
              <button type="submit" className="btn primary" disabled={busy}>
                <Plus size={16} strokeWidth={1.75} />
                {busy ? 'Создание…' : 'Создать заказ'}
              </button>
            </div>
          </form>
        </div>
      )}

      <OrderDetailModal
        open={detailOpen}
        api={api}
        order={selected}
        etag={selectedEtag}
        workflows={workflows}
        permissions={permissions}
        currentUserId={session?.user.id ?? null}
        openedFiles={openedFiles}
        onClose={() => setDetailOpen(false)}
        onOrderUpdated={(updated, nextEtag, text) => {
          setSelected(updated);
          setSelectedEtag(nextEtag);
          setOrders((prev) => {
            if (archiveFilter === 'active' && updated.archived) {
              return prev.filter((o) => o.id !== updated.id);
            }
            return prev.map((o) => (o.id === updated.id ? updated : o));
          });
          if (text) showMessage(text, 'success');
        }}
        onUploadBrowserFiles={enqueueBrowserFiles}
        onPickLocalFiles={(opts) => void pickFilesForUpload(opts)}
        onUploadLocalPathAsVersion={(opened) => void uploadLocalPathAsVersion(opened)}
        onDownloadAndOpen={handleDownloadAndOpen}
        onError={reportError}
      />

      <WorkflowsModal
        open={workflowsOpen}
        api={api}
        workflows={workflows}
        canWrite={hasPerm('workflows.write')}
        onClose={() => setWorkflowsOpen(false)}
        onChanged={async (text) => {
          showMessage(text, 'success');
          await loadWorkflows();
        }}
        onError={reportError}
      />

      <ConfirmDialog
        open={Boolean(deleteFileTarget)}
        title="Удалить файл?"
        description={`Файл «${deleteFileTarget?.currentVersion.name || ''}» будет скрыт из списка (логическое удаление). Его можно восстановить позже.`}
        confirmLabel="Удалить"
        danger
        busy={busy}
        onConfirm={() => void confirmDeleteFile()}
        onCancel={() => setDeleteFileTarget(null)}
      />
    </div>
  );
}
