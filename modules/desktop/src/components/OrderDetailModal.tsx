import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Archive,
  ArrowDown,
  ArrowUp,
  Check,
  Download,
  ExternalLink,
  FileText,
  History,
  MessageSquare,
  Pause,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Send,
  SkipForward,
  SlidersHorizontal,
  Trash2,
  Upload,
  Users,
  X
} from 'lucide-react';
import { ApiClient, ApiError } from '../api/client';
import type {
  ApiFile,
  CommentItem,
  DocumentApprovalMode,
  DocumentApprovals,
  DocumentCategory,
  DocumentLink,
  FileVersion,
  HistoryItem,
  LocalOpenedFile,
  MaterialSource,
  Order,
  OrderStage,
  OrderTransitionAction,
  Participant,
  ParticipantKind,
  StageTransitionAction,
  Visibility,
  Workflow
} from '../types';
import { useFocusTrap } from '../utils/focusTrap';
import {
  createEmptyEditableStage,
  toEditableStages,
  toStageInputs,
  type ApprovalMode,
  type EditableStage,
  type ReadinessKind
} from '../utils/stages';
import {
  fileFormatLabel,
  formatBytes,
  formatDate,
  formatDateTime,
  historyActionLabel,
  orderStateLabel,
  stageStateLabel,
  UUID_PATTERN,
  visibilityLabel
} from '../utils/format';
import ConfirmDialog from './ConfirmDialog';
import Status from './Status';

type TabId = 'overview' | 'materials' | 'comments' | 'history' | 'participants';

interface OrderDetailModalProps {
  open: boolean;
  api: ApiClient;
  order: Order | null;
  etag: string | null;
  workflows: Workflow[];
  permissions: string[];
  currentUserId?: string | null;
  openedFiles: Record<string, LocalOpenedFile>;
  onClose: () => void;
  onOrderUpdated: (order: Order, etag: string | null, notice?: string) => void;
  onUploadBrowserFiles: (files: File[], opts: { orderId: string; fileId: string | null; visibility: Visibility; source: MaterialSource }) => void;
  onPickLocalFiles: (opts: { orderId: string; fileId: string | null; visibility: Visibility; source: MaterialSource }) => void;
  onUploadLocalPathAsVersion: (opened: LocalOpenedFile) => void;
  onDownloadAndOpen: (file: ApiFile, version: FileVersion, openInEditor: boolean) => Promise<void>;
  onError: (error: unknown) => void;
}

export default function OrderDetailModal({
  open,
  api,
  order,
  etag,
  workflows,
  permissions,
  currentUserId = null,
  openedFiles,
  onClose,
  onOrderUpdated,
  onUploadBrowserFiles,
  onPickLocalFiles,
  onUploadLocalPathAsVersion,
  onDownloadAndOpen,
  onError
}: OrderDetailModalProps) {
  const modalRef = useRef<HTMLElement | null>(null);
  const loadSeqRef = useRef(0);
  const [tab, setTab] = useState<TabId>('overview');
  const [busy, setBusy] = useState(false);
  const [conflict, setConflict] = useState(false);
  const [stages, setStages] = useState<OrderStage[]>([]);
  const [stagesEtag, setStagesEtag] = useState<string | null>(null);
  const [stagesError, setStagesError] = useState<string | null>(null);
  const [editingStages, setEditingStages] = useState(false);
  const [draftStages, setDraftStages] = useState<EditableStage[]>([]);
  const [selectedWorkflowId, setSelectedWorkflowId] = useState('');
  const [comments, setComments] = useState<CommentItem[]>([]);
  const [commentsError, setCommentsError] = useState<string | null>(null);
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [participants, setParticipants] = useState<Participant[]>([]);
  const [participantsEtag, setParticipantsEtag] = useState<string | null>(null);
  const [participantsError, setParticipantsError] = useState<string | null>(null);
  const [files, setFiles] = useState<ApiFile[]>([]);
  const [filesError, setFilesError] = useState<string | null>(null);
  const [documents, setDocuments] = useState<DocumentLink[]>([]);
  const [documentsError, setDocumentsError] = useState<string | null>(null);
  const [approvalsMap, setApprovalsMap] = useState<Record<string, DocumentApprovals>>({});
  const [approvalReasons, setApprovalReasons] = useState<Record<string, string>>({});
  const [pinCategory, setPinCategory] = useState<DocumentCategory>('working');
  const [pinApprovalMode, setPinApprovalMode] = useState<DocumentApprovalMode>('employee');
  const [pinStageId, setPinStageId] = useState('');
  const [versionsFile, setVersionsFile] = useState<ApiFile | null>(null);
  const [versions, setVersions] = useState<FileVersion[]>([]);
  const [versionsEtag, setVersionsEtag] = useState<string | null>(null);

  const [editTitle, setEditTitle] = useState('');
  const [editSource, setEditSource] = useState('');
  const [editDeadline, setEditDeadline] = useState('');
  const [editDescription, setEditDescription] = useState('');

  const [commentText, setCommentText] = useState('');
  const [commentVisibility, setCommentVisibility] = useState<Visibility>('internal');

  const [newPartUserId, setNewPartUserId] = useState('');
  const [newPartKind, setNewPartKind] = useState<ParticipantKind>('employee');

  const [uploadVisibility, setUploadVisibility] = useState<Visibility>('internal');
  const [dragActive, setDragActive] = useState(false);

  const [confirmArchive, setConfirmArchive] = useState(false);
  const [deleteFileTarget, setDeleteFileTarget] = useState<ApiFile | null>(null);
  const [orderActionDialog, setOrderActionDialog] = useState<'cancel' | 'reopen' | null>(null);
  const [orderActionReason, setOrderActionReason] = useState('');

  useFocusTrap(open && !confirmArchive && !deleteFileTarget && !orderActionDialog, modalRef);

  const hasPerm = (code: string) => permissions.includes(code);

  const syncForm = useCallback((o: Order) => {
    setEditTitle(o.title || '');
    setEditSource(o.source || '');
    const dateVal = o.deadlineDate || (o.deadline ? o.deadline.slice(0, 10) : '');
    setEditDeadline(dateVal);
    setEditDescription(o.description || '');
    setSelectedWorkflowId(o.workflowId || '');
  }, []);

  const loadOrderData = useCallback(
    async (orderId: string, notice?: string) => {
      const seq = ++loadSeqRef.current;
      setBusy(true);
      setConflict(false);
      setStagesError(null);
      setCommentsError(null);
      setHistoryError(null);
      setParticipantsError(null);
      setFilesError(null);
      setDocumentsError(null);
      try {
        const fresh = await api.getOrder(orderId);
        if (seq !== loadSeqRef.current) return;
        onOrderUpdated(fresh.data, fresh.etag, notice);
        syncForm(fresh.data);
        const [stRes, cRes, hRes, pRes, fRes, dRes] = await Promise.allSettled([
          api.listOrderStages(orderId),
          api.listOrderComments(orderId),
          api.listOrderHistory(orderId),
          api.listOrderParticipants(orderId),
          api.listFiles({ orderId, deleted: false }),
          api.listOrderDocuments(orderId)
        ]);
        if (seq !== loadSeqRef.current) return;
        if (stRes.status === 'fulfilled') {
          setStages([...stRes.value.data.data].sort((a, b) => a.position - b.position));
          setStagesEtag(stRes.value.etag);
        } else {
          setStages([]);
          setStagesError(stRes.reason instanceof Error ? stRes.reason.message : 'Не удалось загрузить этапы заказа.');
        }
        setEditingStages(false);
        if (cRes.status === 'fulfilled') {
          setComments(cRes.value.data);
        } else {
          setComments([]);
          setCommentsError(cRes.reason instanceof Error ? cRes.reason.message : 'Не удалось загрузить комментарии.');
        }
        if (hRes.status === 'fulfilled') {
          setHistory(hRes.value.data);
        } else {
          setHistory([]);
          setHistoryError(hRes.reason instanceof Error ? hRes.reason.message : 'Не удалось загрузить историю.');
        }
        if (pRes.status === 'fulfilled') {
          setParticipants(pRes.value.data.data);
          setParticipantsEtag(pRes.value.etag);
        } else {
          setParticipants([]);
          setParticipantsError(pRes.reason instanceof Error ? pRes.reason.message : 'Не удалось загрузить участников.');
        }
        if (fRes.status === 'fulfilled') {
          setFiles(fRes.value.data);
        } else {
          setFiles([]);
          setFilesError(fRes.reason instanceof Error ? fRes.reason.message : 'Не удалось загрузить материалы.');
        }
        if (dRes.status === 'fulfilled') {
          const docs = dRes.value.data;
          setDocuments(docs);
          const nextApprovals: Record<string, DocumentApprovals> = {};
          await Promise.all(
            docs
              .filter((d) => d.state === 'active' && d.approvalMode !== 'none')
              .map(async (d) => {
                try {
                  nextApprovals[d.id] = await api.listDocumentApprovals(orderId, d.id);
                } catch {}
              })
          );
          if (seq !== loadSeqRef.current) return;
          setApprovalsMap(nextApprovals);
        } else {
          setDocuments([]);
          setDocumentsError(dRes.reason instanceof Error ? dRes.reason.message : 'Не удалось загрузить согласования материалов.');
        }
      } catch (error) {
        if (seq === loadSeqRef.current) {
          onError(error);
        }
      } finally {
        if (seq === loadSeqRef.current) {
          setBusy(false);
        }
      }
    },
    [api, onError, onOrderUpdated, syncForm]
  );

  useEffect(() => {
    if (!open || !order) return;
    syncForm(order);
    void loadOrderData(order.id);
  }, [open, order?.id]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !busy && !confirmArchive && !deleteFileTarget) onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, busy, confirmArchive, deleteFileTarget, onClose]);

  if (!open || !order) return null;

  function handleMutationError(error: unknown) {
    if (error instanceof ApiError && (error.status === 412 || error.status === 428)) {
      setConflict(true);
    }
    onError(error);
  }

  async function saveOrder(e: React.FormEvent) {
    e.preventDefault();
    if (!order || !etag) return;
    setBusy(true);
    try {
      const res = await api.updateOrder(
        order.id,
        {
          title: editTitle.trim(),
          description: editDescription.trim(),
          ...(editSource.trim() ? { source: editSource.trim() } : {}),
          deadlineDate: editDeadline || null
        },
        etag
      );
      setConflict(false);
      loadSeqRef.current += 1;
      onOrderUpdated(res.data, res.etag, `Заказ ${res.data.number} сохранён.`);
      syncForm(res.data);
    } catch (error) {
      handleMutationError(error);
    } finally {
      setBusy(false);
    }
  }

  async function handleArchive() {
    if (!order || !etag) return;
    setBusy(true);
    try {
      const res = await api.archiveOrder(order.id, etag);
      setConfirmArchive(false);
      setConflict(false);
      loadSeqRef.current += 1;
      onOrderUpdated(res.data, res.etag, `Заказ ${res.data.number} перенесён в архив.`);
    } catch (error) {
      handleMutationError(error);
    } finally {
      setBusy(false);
    }
  }

  async function handleOrderTransition(action: OrderTransitionAction, reason?: string) {
    if (!order || !etag) return;
    setBusy(true);
    try {
      const payload = reason?.trim() ? { action, reason: reason.trim() } : { action };
      const res = await api.transitionOrder(order.id, payload, etag);
      setConflict(false);
      setOrderActionDialog(null);
      setOrderActionReason('');
      loadSeqRef.current += 1;
      onOrderUpdated(res.data, res.etag, `Состояние заказа ${res.data.number}: ${orderStateLabel(res.data.state)}.`);
      await loadOrderData(order.id);
    } catch (error) {
      handleMutationError(error);
    } finally {
      setBusy(false);
    }
  }

  async function handleStageTransition(stageId: string, action: StageTransitionAction) {
    if (!order || !etag) return;
    setBusy(true);
    try {
      await api.transitionStage(order.id, stageId, { action }, etag);
      setConflict(false);
      await loadOrderData(order.id, 'Состояние этапа обновлено.');
    } catch (error) {
      handleMutationError(error);
    } finally {
      setBusy(false);
    }
  }

  async function handleAssignStageToSelf(stageId: string) {
    if (!order || !etag || !currentUserId) return;
    setBusy(true);
    try {
      await api.assignStage(order.id, stageId, currentUserId, etag);
      setConflict(false);
      await loadOrderData(order.id, 'Ответственный на этап назначен.');
    } catch (error) {
      handleMutationError(error);
    } finally {
      setBusy(false);
    }
  }

  async function handleAcceptStage(stageId: string) {
    if (!order || !etag) return;
    setBusy(true);
    try {
      await api.stageAssignmentAction(order.id, stageId, 'accept', etag);
      setConflict(false);
      await loadOrderData(order.id, 'Этап принят в работу.');
    } catch (error) {
      handleMutationError(error);
    } finally {
      setBusy(false);
    }
  }

  async function handleApplyWorkflow() {
    if (!order || !etag || !selectedWorkflowId) return;
    setBusy(true);
    try {
      const versionsRes = await api.listWorkflowVersions(selectedWorkflowId);
      const latestVersion = [...versionsRes.data].sort((a, b) => b.version - a.version)[0];
      if (!latestVersion) {
        throw new Error('У выбранного шаблона нет опубликованной версии. Опубликуйте версию в «Настройка этапов».');
      }
      const applied = await api.applyWorkflowVersion(order.id, selectedWorkflowId, latestVersion.id, etag);
      setConflict(false);
      loadSeqRef.current += 1;
      onOrderUpdated(applied.data, applied.etag, 'Шаблон этапов назначен заказу.');
      await loadOrderData(order.id);
    } catch (error) {
      handleMutationError(error);
    } finally {
      setBusy(false);
    }
  }

  function startEditOrderStages() {
    setDraftStages(toEditableStages(stages));
    setEditingStages(true);
  }

  function updateDraftStage(index: number, patch: Partial<EditableStage>) {
    setDraftStages((prev) => prev.map((x, i) => (i === index ? { ...x, ...patch } : x)));
  }

  function toggleDraftDependency(stageIdx: number, depKey: string) {
    setDraftStages((prev) =>
      prev.map((item, i) => {
        if (i !== stageIdx) return item;
        const exists = item.depKeys.includes(depKey);
        return { ...item, depKeys: exists ? item.depKeys.filter((k) => k !== depKey) : [...item.depKeys, depKey] };
      })
    );
  }

  function toggleDraftReadiness(stageIdx: number, flag: ReadinessKind) {
    setDraftStages((prev) =>
      prev.map((item, i) => {
        if (i !== stageIdx) return item;
        const exists = item.readiness.includes(flag);
        const next = exists ? item.readiness.filter((r) => r !== flag) : [...item.readiness, flag];
        return { ...item, readiness: next.length ? next : ['manual'] };
      })
    );
  }

  async function saveOrderStages() {
    if (!order || !stagesEtag) return;
    const cleaned = toStageInputs(draftStages);
    if (!cleaned.length) {
      onError(new Error('Добавьте хотя бы один этап.'));
      return;
    }
    setBusy(true);
    try {
      const res = await api.replaceOrderStages(order.id, cleaned, stagesEtag);
      setStages([...res.data].sort((a, b) => a.position - b.position));
      setStagesEtag(res.etag);
      setEditingStages(false);
      setConflict(false);
      await loadOrderData(order.id, 'Этапы заказа обновлены.');
    } catch (error) {
      handleMutationError(error);
    } finally {
      setBusy(false);
    }
  }

  async function handleAddComment(e: React.FormEvent) {
    e.preventDefault();
    if (!order || !commentText.trim()) return;
    setBusy(true);
    try {
      const created = await api.createComment(order.id, commentText.trim(), commentVisibility);
      setComments((prev) => [...prev, created]);
      setCommentText('');
    } catch (error) {
      onError(error);
    } finally {
      setBusy(false);
    }
  }

  async function handleSaveParticipants(nextList: Participant[]) {
    if (!order || !participantsEtag) return;
    setBusy(true);
    try {
      const res = await api.replaceOrderParticipants(order.id, nextList, participantsEtag);
      setParticipants(res.data);
      setParticipantsEtag(res.etag);
    } catch (error) {
      handleMutationError(error);
    } finally {
      setBusy(false);
    }
  }

  async function handleAddParticipant(e: React.FormEvent) {
    e.preventDefault();
    const uid = newPartUserId.trim();
    if (!UUID_PATTERN.test(uid)) {
      onError(new Error('Укажите корректный UUID пользователя.'));
      return;
    }
    await handleSaveParticipants([...participants, { userId: uid, kind: newPartKind }]);
    setNewPartUserId('');
  }

  async function openVersions(file: ApiFile) {
    setBusy(true);
    try {
      const [fileMeta, vRes] = await Promise.all([api.getFile(file.id), api.listFileVersions(file.id)]);
      setVersionsFile(fileMeta.data);
      setVersionsEtag(fileMeta.etag);
      setVersions(vRes.data);
    } catch (error) {
      onError(error);
    } finally {
      setBusy(false);
    }
  }

  async function handleRestoreVersion(fileId: string, versionId: string) {
    if (!versionsEtag || !order) return;
    setBusy(true);
    try {
      await api.restoreFileVersion(fileId, versionId, versionsEtag);
      await loadOrderData(order.id);
      if (versionsFile) await openVersions(versionsFile);
    } catch (error) {
      handleMutationError(error);
    } finally {
      setBusy(false);
    }
  }

  async function handlePinFileAsDocument(file: ApiFile) {
    if (!order) return;
    setBusy(true);
    try {
      const audiences: Array<'internal' | 'client'> =
        file.currentVersion.visibility === 'external' ? ['internal', 'client'] : ['internal'];
      const res = await api.createOrderDocument(order.id, {
        fileId: file.id,
        versionId: file.currentVersion.id,
        stageId: pinStageId || null,
        category: pinCategory,
        required: true,
        audiences,
        approvalMode: pinApprovalMode
      });
      let confirmedLink = res.data;
      if (confirmedLink.state === 'pending') {
        try {
          const reconciled = await api.reconcileOrderDocument(order.id, confirmedLink.id);
          confirmedLink = reconciled.data;
        } catch (reconcileError) {
          await loadOrderData(order.id);
          handleMutationError(reconcileError);
          return;
        }
      }
      if (confirmedLink.state !== 'active') {
        await loadOrderData(order.id);
        onError(
          new Error(
            `Сервер не подтвердил привязку материала «${file.currentVersion.name}» (состояние: ${confirmedLink.state}).`
          )
        );
        return;
      }
      await loadOrderData(order.id, `Материал «${file.currentVersion.name}» закреплён за заказом.`);
    } catch (error) {
      handleMutationError(error);
    } finally {
      setBusy(false);
    }
  }

  async function handleDocumentDecision(doc: DocumentLink, decision: 'approved' | 'rejected') {
    if (!order) return;
    const reason = (approvalReasons[doc.id] || '').trim() || null;
    if (decision === 'rejected' && !reason) {
      onError(new Error('Укажите причину отклонения материала.'));
      return;
    }
    setBusy(true);
    try {
      await api.approveDocumentVersion(
        order.id,
        doc.id,
        { versionId: doc.versionId, decision, reason },
        `"${doc.id}:${doc.revision}"`
      );
      setApprovalReasons((prev) => ({ ...prev, [doc.id]: '' }));
      await loadOrderData(order.id, decision === 'approved' ? 'Материал согласован.' : 'Материал отклонён.');
    } catch (error) {
      handleMutationError(error);
    } finally {
      setBusy(false);
    }
  }

  async function handleDeleteFile() {
    if (!deleteFileTarget || !order) return;
    setBusy(true);
    try {
      const meta = await api.getFile(deleteFileTarget.id);
      if (!meta.etag) throw new Error('Не удалось получить ETag файла.');
      await api.deleteFile(deleteFileTarget.id, meta.etag);
      setDeleteFileTarget(null);
      if (versionsFile?.id === deleteFileTarget.id) setVersionsFile(null);
      await loadOrderData(order.id);
    } catch (error) {
      handleMutationError(error);
    } finally {
      setBusy(false);
    }
  }

  const activeWorkflows = workflows.filter((w) => !w.archived);
  const canManageLifecycle = hasPerm('orders.lifecycle.manage') && !order.archived;
  const canExecuteStages = hasPerm('orders.stages.execute') && !order.archived && order.state === 'active';

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="order-detail-title"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && !busy && !confirmArchive && !deleteFileTarget) onClose();
      }}
    >
      <section className="modal wide-modal detail-modal" ref={modalRef}>
        <div className="modal-head">
          <div>
            <div className="detail-title-row">
              <h2 id="order-detail-title">{order.title}</h2>
              <Status value={order.archived ? 'Архив' : orderStateLabel(order.state)} />
              {order.externalStatus && <Status value={order.externalStatus} />}
            </div>
            <p>
              Заказ {order.number} · Срок: {formatDate(order.deadlineDate || order.deadline)} · Обновлён: {formatDateTime(order.updatedAt)}
            </p>
          </div>
          <div className="modal-head-actions">
            <button
              type="button"
              className="btn secondary"
              onClick={() => void loadOrderData(order.id)}
              disabled={busy}
            >
              <RefreshCw size={16} strokeWidth={1.75} />
              Обновить
            </button>
            <button type="button" className="icon-btn" aria-label="Закрыть" onClick={onClose}>
              <X size={16} strokeWidth={1.75} />
            </button>
          </div>
        </div>

        {conflict && (
          <div className="conflict-banner" role="alert">
            <span>Заказ был изменён другим пользователем. Автоматическая перезапись заблокирована.</span>
            <button type="button" className="btn secondary" onClick={() => void loadOrderData(order.id)}>
              Загрузить актуальную версию
            </button>
          </div>
        )}

        <div className="tabs" role="tablist">
          <button type="button" role="tab" aria-selected={tab === 'overview'} className={`tab ${tab === 'overview' ? 'active' : ''}`} onClick={() => setTab('overview')}>
            Основное и этапы
          </button>
          <button type="button" role="tab" aria-selected={tab === 'materials'} className={`tab ${tab === 'materials' ? 'active' : ''}`} onClick={() => setTab('materials')}>
            <FileText size={16} strokeWidth={1.75} />
            Материалы ({files.length})
          </button>
          <button type="button" role="tab" aria-selected={tab === 'comments'} className={`tab ${tab === 'comments' ? 'active' : ''}`} onClick={() => setTab('comments')}>
            <MessageSquare size={16} strokeWidth={1.75} />
            Комментарии ({comments.length})
          </button>
          <button type="button" role="tab" aria-selected={tab === 'history'} className={`tab ${tab === 'history' ? 'active' : ''}`} onClick={() => setTab('history')}>
            <History size={16} strokeWidth={1.75} />
            История ({history.length})
          </button>
          <button type="button" role="tab" aria-selected={tab === 'participants'} className={`tab ${tab === 'participants' ? 'active' : ''}`} onClick={() => setTab('participants')}>
            <Users size={16} strokeWidth={1.75} />
            Участники ({participants.length})
          </button>
        </div>

        {tab === 'overview' && (
          <div className="tab-body">
            {canManageLifecycle && (
              <div className="lifecycle-bar">
                <span className="section-label">Состояние заказа: {orderStateLabel(order.state)}</span>
                <div className="file-card-actions">
                  {order.state === 'draft' && (
                    <button type="button" className="btn primary" disabled={busy} onClick={() => void handleOrderTransition('start')}>
                      <Play size={16} strokeWidth={1.75} />
                      Запустить в работу
                    </button>
                  )}
                  {order.state === 'active' && (
                    <>
                      <button type="button" className="btn secondary" disabled={busy} onClick={() => void handleOrderTransition('pause')}>
                        <Pause size={16} strokeWidth={1.75} />
                        Приостановить
                      </button>
                      <button type="button" className="btn primary" disabled={busy} onClick={() => void handleOrderTransition('complete')}>
                        <Check size={16} strokeWidth={1.75} />
                        Завершить заказ
                      </button>
                    </>
                  )}
                  {order.state === 'paused' && (
                    <button type="button" className="btn primary" disabled={busy} onClick={() => void handleOrderTransition('resume')}>
                      <Play size={16} strokeWidth={1.75} />
                      Возобновить
                    </button>
                  )}
                  {order.state === 'completed' && (
                    <>
                      <button type="button" className="btn primary" disabled={busy} onClick={() => void handleOrderTransition('deliver')}>
                        <Check size={16} strokeWidth={1.75} />
                        Выдать клиенту
                      </button>
                      <button
                        type="button"
                        className="btn secondary"
                        disabled={busy}
                        onClick={() => {
                          setOrderActionReason('');
                          setOrderActionDialog('reopen');
                        }}
                      >
                        <RotateCcw size={16} strokeWidth={1.75} />
                        Вернуть в работу
                      </button>
                    </>
                  )}
                  {(order.state === 'draft' || order.state === 'active' || order.state === 'paused') && (
                    <button
                      type="button"
                      className="btn danger-outline"
                      disabled={busy}
                      onClick={() => {
                        setOrderActionReason('');
                        setOrderActionDialog('cancel');
                      }}
                    >
                      Отменить заказ
                    </button>
                  )}
                </div>
              </div>
            )}

            <div className="stage-section">
              <div className="wf-stages-head">
                <div className="section-label">Производственные этапы</div>
                {!order.archived && hasPerm('orders.stages.manage') && !editingStages && stages.length > 0 && (
                  <button type="button" className="btn secondary" onClick={startEditOrderStages} disabled={busy}>
                    <SlidersHorizontal size={16} strokeWidth={1.75} />
                    Настроить этапы
                  </button>
                )}
              </div>

              {stagesError ? (
                <div className="conflict-banner" role="alert">
                  <span>{stagesError}</span>
                  <button type="button" className="btn secondary" onClick={() => void loadOrderData(order.id)}>
                    Повторить
                  </button>
                </div>
              ) : !editingStages ? (
                stages.length ? (
                  <div className="stage-stepper">
                    {stages.map((st, idx) => {
                      const isCurrent = st.state === 'in_progress';
                      const isCompleted = st.state === 'completed';
                      const isSkipped = st.state === 'skipped';
                      return (
                        <div
                          key={st.id}
                          className={`stage-card ${isCurrent ? 'current' : ''} ${isCompleted ? 'completed' : ''} ${isSkipped ? 'skipped' : ''}`}
                        >
                          <div className="stage-card-head">
                            <span className="stage-index">{isCompleted ? <Check size={14} strokeWidth={2} /> : idx + 1}</span>
                            <span className="stage-texts">
                              <b>{st.name}</b>
                              <small>
                                {stageStateLabel(st.state)} · {st.externalStatus}
                              </small>
                            </span>
                          </div>
                          {(canExecuteStages || (hasPerm('orders.stages.assign') && !order.archived && order.state === 'active')) && (
                            <div className="stage-card-actions">
                              {hasPerm('orders.stages.assign') &&
                                !order.archived &&
                                order.state === 'active' &&
                                currentUserId &&
                                st.assigneeId !== currentUserId &&
                                !isCompleted &&
                                !isSkipped && (
                                  <button
                                    type="button"
                                    className="btn secondary"
                                    disabled={busy}
                                    onClick={() => void handleAssignStageToSelf(st.id)}
                                  >
                                    Назначить на себя
                                  </button>
                                )}
                              {canExecuteStages &&
                                currentUserId &&
                                st.assigneeId === currentUserId &&
                                !st.accepted &&
                                !isCompleted &&
                                !isSkipped && (
                                  <button
                                    type="button"
                                    className="btn secondary"
                                    disabled={busy}
                                    onClick={() => void handleAcceptStage(st.id)}
                                  >
                                    Принять этап
                                  </button>
                                )}
                              {canExecuteStages && st.state === 'ready' && (
                                <button
                                  type="button"
                                  className="btn primary"
                                  disabled={busy}
                                  onClick={() => void handleStageTransition(st.id, 'start')}
                                >
                                  <Play size={16} strokeWidth={1.75} />
                                  Начать
                                </button>
                              )}
                              {canExecuteStages && st.state === 'ready' && st.required === false && (
                                <button
                                  type="button"
                                  className="btn secondary"
                                  disabled={busy}
                                  onClick={() => void handleStageTransition(st.id, 'skip')}
                                >
                                  <SkipForward size={16} strokeWidth={1.75} />
                                  Пропустить
                                </button>
                              )}
                              {canExecuteStages && st.state === 'in_progress' && (
                                <button
                                  type="button"
                                  className="btn primary"
                                  disabled={busy}
                                  onClick={() => void handleStageTransition(st.id, 'complete')}
                                >
                                  <Check size={16} strokeWidth={1.75} />
                                  Завершить
                                </button>
                              )}
                              {canExecuteStages && st.state === 'completed' && (
                                <button
                                  type="button"
                                  className="btn secondary"
                                  disabled={busy}
                                  onClick={() => void handleStageTransition(st.id, 'rework')}
                                >
                                  <RotateCcw size={16} strokeWidth={1.75} />
                                  На доработку
                                </button>
                              )}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <div className="versions-box">
                    <div className="muted-note">Этапы ещё не назначены заказу.</div>
                    {!order.archived && hasPerm('orders.stages.manage') && activeWorkflows.length > 0 && (
                      <div className="participant-form">
                        <select
                          aria-label="Шаблон этапов"
                          value={selectedWorkflowId}
                          onChange={(e) => setSelectedWorkflowId(e.target.value)}
                          disabled={busy}
                        >
                          <option value="">Выберите шаблон этапов…</option>
                          {activeWorkflows.map((wf) => (
                            <option key={wf.id} value={wf.id}>
                              {wf.name}
                            </option>
                          ))}
                        </select>
                        <button
                          type="button"
                          className="btn primary"
                          disabled={busy || !selectedWorkflowId}
                          onClick={() => void handleApplyWorkflow()}
                        >
                          Назначить шаблон
                        </button>
                      </div>
                    )}
                  </div>
                )
              ) : (
                <div className="versions-box">
                  <div className="wf-stages-list">
                    {draftStages.map((st, idx) => {
                      const isCurrent = Boolean(st.id && st.id === order.currentStageId);
                      return (
                        <div className="wf-stage-item" key={st.key}>
                          <div className="wf-stage-row">
                            <span className="wf-pos">{idx + 1}</span>
                            <input
                              aria-label={`Этап заказа ${idx + 1}`}
                              value={st.name}
                              onChange={(e) => updateDraftStage(idx, { name: e.target.value })}
                              placeholder="Название этапа"
                            />
                            <input
                              aria-label={`Статус этапа ${idx + 1}`}
                              value={st.externalStatus}
                              onChange={(e) => updateDraftStage(idx, { externalStatus: e.target.value })}
                              placeholder="Отображаемый статус"
                            />
                            <div className="wf-stage-btns">
                              <button
                                type="button"
                                className="icon-btn"
                                aria-label="Переместить выше"
                                disabled={idx === 0}
                                onClick={() =>
                                  setDraftStages((prev) => {
                                    const next = [...prev];
                                    const [m] = next.splice(idx, 1);
                                    next.splice(idx - 1, 0, m);
                                    return next;
                                  })
                                }
                              >
                                <ArrowUp size={16} strokeWidth={1.75} />
                              </button>
                              <button
                                type="button"
                                className="icon-btn"
                                aria-label="Переместить ниже"
                                disabled={idx === draftStages.length - 1}
                                onClick={() =>
                                  setDraftStages((prev) => {
                                    const next = [...prev];
                                    const [m] = next.splice(idx, 1);
                                    next.splice(idx + 1, 0, m);
                                    return next;
                                  })
                                }
                              >
                                <ArrowDown size={16} strokeWidth={1.75} />
                              </button>
                              <button
                                type="button"
                                className="icon-btn"
                                aria-label="Удалить этап"
                                disabled={isCurrent || draftStages.length <= 1}
                                onClick={() =>
                                  setDraftStages((prev) => {
                                    const removedKey = prev[idx]?.key;
                                    return prev
                                      .filter((_, i) => i !== idx)
                                      .map((item) => ({ ...item, depKeys: item.depKeys.filter((k) => k !== removedKey) }));
                                  })
                                }
                              >
                                <Trash2 size={16} strokeWidth={1.75} />
                              </button>
                            </div>
                          </div>
                          <div className="wf-stage-meta">
                            <label className="wf-check">
                              <input
                                type="checkbox"
                                checked={st.required}
                                onChange={(e) => updateDraftStage(idx, { required: e.target.checked })}
                              />
                              Обязательный
                            </label>
                            <label className="wf-inline-select">
                              <span>Согласование:</span>
                              <select
                                aria-label={`Согласование этапа заказа ${idx + 1}`}
                                value={st.approvalMode ?? 'none'}
                                onChange={(e) => updateDraftStage(idx, { approvalMode: e.target.value as ApprovalMode })}
                              >
                                <option value="none">Нет</option>
                                <option value="employee">Сотрудник</option>
                                <option value="client">Клиент</option>
                                <option value="both">Сотрудник и клиент</option>
                              </select>
                            </label>
                            <label className="wf-check">
                              <input
                                type="checkbox"
                                checked={st.readiness.includes('materials')}
                                onChange={() => toggleDraftReadiness(idx, 'materials')}
                              />
                              Нужны материалы
                            </label>
                            <label className="wf-check">
                              <input
                                type="checkbox"
                                checked={st.readiness.includes('approvals')}
                                onChange={() => toggleDraftReadiness(idx, 'approvals')}
                              />
                              Нужно согласование
                            </label>
                          </div>
                          {draftStages.length > 1 && (
                            <div className="wf-stage-deps">
                              <small>Зависит от:</small>
                              {draftStages.map((other, otherIdx) =>
                                other.key === st.key ? null : (
                                  <label className="wf-check" key={other.key}>
                                    <input
                                      type="checkbox"
                                      checked={st.depKeys.includes(other.key)}
                                      onChange={() => toggleDraftDependency(idx, other.key)}
                                    />
                                    {otherIdx + 1}. {other.name || `Этап ${otherIdx + 1}`}
                                  </label>
                                )
                              )}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                  <div className="modal-actions">
                    <button
                      type="button"
                      className="btn secondary"
                      onClick={() => setDraftStages((prev) => [...prev, createEmptyEditableStage()])}
                    >
                      <Plus size={16} strokeWidth={1.75} />
                      Добавить этап
                    </button>
                    <button type="button" className="btn secondary" onClick={() => setEditingStages(false)}>
                      Отмена
                    </button>
                    <button type="button" className="btn primary" onClick={() => void saveOrderStages()} disabled={busy}>
                      <Save size={16} strokeWidth={1.75} />
                      Сохранить
                    </button>
                  </div>
                </div>
              )}
            </div>

            <form className="edit-grid" onSubmit={saveOrder}>
              <div className="field-col">
                <label htmlFor="edit-order-title">Название заказа *</label>
                <input
                  id="edit-order-title"
                  value={editTitle}
                  onChange={(e) => setEditTitle(e.target.value)}
                  disabled={busy || order.archived || !hasPerm('orders.write')}
                  required
                  maxLength={256}
                />
              </div>
              <div className="field-col">
                <label htmlFor="edit-order-deadline">Срок</label>
                <input
                  id="edit-order-deadline"
                  type="date"
                  value={editDeadline}
                  onChange={(e) => setEditDeadline(e.target.value)}
                  disabled={busy || order.archived || !hasPerm('orders.write')}
                />
              </div>
              <div className="field-col">
                <label htmlFor="edit-order-source">Источник обращения</label>
                <input
                  id="edit-order-source"
                  value={editSource}
                  onChange={(e) => setEditSource(e.target.value)}
                  placeholder="Телефон, почта, мессенджер"
                  disabled={busy || order.archived || !hasPerm('orders.write')}
                  maxLength={128}
                />
              </div>
              <div className="field-col">
                <label htmlFor="edit-order-client">Клиент (UUID)</label>
                <input id="edit-order-client" value={order.clientId || 'Не назначен'} disabled />
              </div>
              <div className="field-col field-full">
                <label htmlFor="edit-order-desc">Описание</label>
                <textarea
                  id="edit-order-desc"
                  value={editDescription}
                  onChange={(e) => setEditDescription(e.target.value)}
                  disabled={busy || order.archived || !hasPerm('orders.write')}
                  maxLength={10000}
                />
              </div>
              <div className="modal-actions field-full">
                {!order.archived && hasPerm('orders.archive') && (
                  <button type="button" className="btn danger-outline" onClick={() => setConfirmArchive(true)} disabled={busy}>
                    <Archive size={16} strokeWidth={1.75} />
                    В архив
                  </button>
                )}
                {!order.archived && hasPerm('orders.write') && (
                  <button type="submit" className="btn primary" disabled={busy}>
                    <Save size={16} strokeWidth={1.75} />
                    Сохранить
                  </button>
                )}
              </div>
            </form>
          </div>
        )}

        {tab === 'materials' && (
          <div className="tab-body">
            {hasPerm('files.upload') && !order.archived && (
              <div
                className={`dropzone ${dragActive ? 'active' : ''}`}
                onDragOver={(e) => {
                  e.preventDefault();
                  setDragActive(true);
                }}
                onDragLeave={() => setDragActive(false)}
                onDrop={(e) => {
                  e.preventDefault();
                  setDragActive(false);
                  const dropped = Array.from(e.dataTransfer.files);
                  if (dropped.length) {
                    onUploadBrowserFiles(dropped, { orderId: order.id, fileId: null, visibility: uploadVisibility, source: 'local' });
                  }
                }}
              >
                <div className="dropzone-controls">
                  <select aria-label="Доступ к файлу" value={uploadVisibility} onChange={(e) => setUploadVisibility(e.target.value as Visibility)}>
                    <option value="internal">Только сотрудники</option>
                    <option value="external">Виден клиенту</option>
                  </select>
                  <button
                    type="button"
                    className="btn primary"
                    onClick={() => onPickLocalFiles({ orderId: order.id, fileId: null, visibility: uploadVisibility, source: 'local' })}
                  >
                    <Upload size={16} strokeWidth={1.75} />
                    Загрузить файл
                  </button>
                </div>
                <small>Перетащите макет сюда или выберите файл (CDR, PSD, AI, PDF и другие, от 5 КБ до 5 ГБ)</small>
              </div>
            )}

            {filesError ? (
              <div className="conflict-banner" role="alert">
                <span>{filesError}</span>
                <button type="button" className="btn secondary" onClick={() => void loadOrderData(order.id)}>
                  Повторить
                </button>
              </div>
            ) : files.length ? (
              <div className="data-list compact-list">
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
                        <button
                          type="button"
                          className="btn secondary"
                          onClick={() => void onDownloadAndOpen(file, file.currentVersion, false)}
                        >
                          <Download size={16} strokeWidth={1.75} />
                          Скачать
                        </button>
                        <button
                          type="button"
                          className="btn secondary"
                          onClick={() => void onDownloadAndOpen(file, file.currentVersion, true)}
                        >
                          <ExternalLink size={16} strokeWidth={1.75} />
                          В редакторе
                        </button>
                        {opened && hasPerm('files.upload') && (
                          <button
                            type="button"
                            className="btn primary"
                            onClick={() => onUploadLocalPathAsVersion(opened)}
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
                              onPickLocalFiles({
                                orderId: order.id,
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
                        {hasPerm('orders.documents.manage') && !order.archived && (
                          <button
                            type="button"
                            className="btn secondary"
                            disabled={busy}
                            onClick={() => void handlePinFileAsDocument(file)}
                          >
                            На согласование
                          </button>
                        )}
                        <button type="button" className="btn secondary" onClick={() => void openVersions(file)}>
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
                      </div>
                    </div>
                  );
                })}
              </div>
            ) : (
              <div className="empty">
                <FileText size={24} strokeWidth={1.75} />
                <b>Материалов пока нет</b>
                <span>Загрузите макет или привяжите входящий файл к заказу.</span>
              </div>
            )}

            {hasPerm('orders.documents.read') && (
              <div className="versions-box">
                <div className="versions-head">
                  <b>Согласование материалов ({documents.length})</b>
                  {hasPerm('orders.documents.manage') && !order.archived && (
                    <div className="wf-stage-meta">
                      <select
                        aria-label="Категория закрепления"
                        value={pinCategory}
                        onChange={(e) => setPinCategory(e.target.value as DocumentCategory)}
                      >
                        <option value="initial">Исходник</option>
                        <option value="working">Рабочий макет</option>
                        <option value="final">Финальный макет</option>
                      </select>
                      <select
                        aria-label="Режим согласования материала"
                        value={pinApprovalMode}
                        onChange={(e) => setPinApprovalMode(e.target.value as DocumentApprovalMode)}
                      >
                        <option value="employee">Согласует сотрудник</option>
                        <option value="both">Сотрудник и клиент</option>
                        <option value="client">Клиент</option>
                        <option value="none">Без согласования</option>
                      </select>
                      {stages.length > 0 && (
                        <select
                          aria-label="Этап для материала"
                          value={pinStageId}
                          onChange={(e) => setPinStageId(e.target.value)}
                        >
                          <option value="">Весь заказ</option>
                          {stages.map((s) => (
                            <option key={s.id} value={s.id}>
                              {s.name}
                            </option>
                          ))}
                        </select>
                      )}
                    </div>
                  )}
                </div>
                {documentsError ? (
                  <div className="conflict-banner" role="alert">
                    <span>{documentsError}</span>
                    <button type="button" className="btn secondary" onClick={() => void loadOrderData(order.id)}>
                      Повторить
                    </button>
                  </div>
                ) : documents.length ? (
                  <div className="data-list compact-list">
                    {documents.map((doc) => {
                      const appr = approvalsMap[doc.id];
                      const canApproveDoc =
                        hasPerm('orders.documents.approve') &&
                        !order.archived &&
                        doc.state === 'active' &&
                        (doc.approvalMode === 'employee' || doc.approvalMode === 'both');
                      return (
                        <div className="file-card" key={doc.id}>
                          <div className="file-card-main">
                            <FileText size={18} strokeWidth={1.75} />
                            <div>
                              <b>{doc.name || `Материал ${doc.id.slice(0, 8)}`}</b>
                              <small>
                                Ревизия {doc.revision} ·{' '}
                                {doc.state === 'active'
                                  ? appr?.satisfied
                                    ? 'Согласовано'
                                    : doc.approvalMode === 'none'
                                      ? 'Закреплён'
                                      : 'Ожидает согласования'
                                  : doc.state}
                                {doc.size ? ` · ${formatBytes(doc.size)}` : ''}
                              </small>
                            </div>
                          </div>
                          {canApproveDoc && (
                            <div className="file-card-actions">
                              <input
                                aria-label={`Комментарий согласования ${doc.id}`}
                                placeholder="Комментарий или причина"
                                value={approvalReasons[doc.id] || ''}
                                onChange={(e) => setApprovalReasons((prev) => ({ ...prev, [doc.id]: e.target.value }))}
                                disabled={busy}
                              />
                              <button
                                type="button"
                                className="btn primary"
                                disabled={busy}
                                onClick={() => void handleDocumentDecision(doc, 'approved')}
                              >
                                <Check size={16} strokeWidth={1.75} />
                                Одобрить
                              </button>
                              <button
                                type="button"
                                className="btn danger-outline"
                                disabled={busy}
                                onClick={() => void handleDocumentDecision(doc, 'rejected')}
                              >
                                Отклонить
                              </button>
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <div className="muted-note">
                    Нажмите «На согласование» рядом с файлом выше, чтобы закрепить версию макета за заказом.
                  </div>
                )}
              </div>
            )}

            {versionsFile && (
              <div className="versions-box">
                <div className="versions-head">
                  <b>Версии: {versionsFile.currentVersion.name}</b>
                  <button type="button" className="icon-btn" aria-label="Скрыть версии" onClick={() => setVersionsFile(null)}>
                    <X size={16} strokeWidth={1.75} />
                  </button>
                </div>
                <div className="data-list compact-list">
                  {versions.map((ver) => {
                    const isActive = ver.id === versionsFile.currentVersion.id;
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
                          <button type="button" className="btn secondary" onClick={() => void onDownloadAndOpen(versionsFile, ver, false)}>
                            <Download size={16} strokeWidth={1.75} />
                            Скачать
                          </button>
                          {!isActive && hasPerm('files.manage') && (
                            <button
                              type="button"
                              className="btn secondary"
                              onClick={() => void handleRestoreVersion(versionsFile.id, ver.id)}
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
          </div>
        )}

        {tab === 'comments' && (
          <div className="tab-body">
            {hasPerm('comments.write') && (
              <form className="comment-form" onSubmit={handleAddComment}>
                <div className="comment-form-top">
                  <label htmlFor="comment-visibility">Доступ</label>
                  <select
                    id="comment-visibility"
                    value={commentVisibility}
                    onChange={(e) => setCommentVisibility(e.target.value as Visibility)}
                    disabled={busy}
                  >
                    <option value="internal">Внутренний (только сотрудники)</option>
                    <option value="external">Внешний (виден клиенту и партнёру)</option>
                  </select>
                </div>
                <textarea
                  aria-label="Текст комментария"
                  placeholder="Введите комментарий по заказу…"
                  value={commentText}
                  onChange={(e) => setCommentText(e.target.value)}
                  disabled={busy}
                  required
                  maxLength={10000}
                />
                <div className="modal-actions">
                  <button type="submit" className="btn primary" disabled={busy || !commentText.trim()}>
                    <Send size={16} strokeWidth={1.75} />
                    Отправить комментарий
                  </button>
                </div>
              </form>
            )}

            {commentsError ? (
              <div className="conflict-banner" role="alert">
                <span>{commentsError}</span>
                <button type="button" className="btn secondary" onClick={() => void loadOrderData(order.id)}>
                  Повторить
                </button>
              </div>
            ) : comments.length ? (
              <div className="data-list compact-list">
                {comments.map((c) => (
                  <div className="comment-card" key={c.id}>
                    <div className="comment-meta">
                      <span className={`status status--${c.visibility === 'external' ? 'info' : 'neutral'}`}>
                        <i />
                        {visibilityLabel(c.visibility)}
                      </span>
                      <small>{formatDateTime(c.createdAt)}</small>
                    </div>
                    <p>{c.text}</p>
                  </div>
                ))}
              </div>
            ) : (
              <div className="empty">
                <MessageSquare size={24} strokeWidth={1.75} />
                <b>Комментариев пока нет</b>
              </div>
            )}
          </div>
        )}

        {tab === 'history' && (
          <div className="tab-body">
            {historyError ? (
              <div className="conflict-banner" role="alert">
                <span>{historyError}</span>
                <button type="button" className="btn secondary" onClick={() => void loadOrderData(order.id)}>
                  Повторить
                </button>
              </div>
            ) : history.length ? (
              <div className="data-list compact-list">
                {history.map((item) => (
                  <div className="data-row" key={item.id}>
                    <History size={18} strokeWidth={1.75} />
                    <div>
                      <b>
                        {item.action
                          ? historyActionLabel(item.action)
                          : item.fromStageName
                            ? `${item.fromStageName} → ${item.stageName}`
                            : `Этап: ${item.stageName || '—'}`}
                      </b>
                      <small>
                        {item.toExternalStatus ? `Статус: ${item.toExternalStatus} · ` : ''}
                        {item.reason ? `Причина: ${item.reason} · ` : ''}
                        {formatDateTime(item.createdAt)}
                      </small>
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="empty">
                <History size={24} strokeWidth={1.75} />
                <b>История изменений пуста</b>
              </div>
            )}
          </div>
        )}

        {tab === 'participants' && (
          <div className="tab-body">
            {hasPerm('orders.participants.manage') && !order.archived && (
              <form className="participant-form" onSubmit={handleAddParticipant}>
                <input
                  aria-label="UUID участника"
                  placeholder="UUID пользователя"
                  value={newPartUserId}
                  onChange={(e) => setNewPartUserId(e.target.value)}
                  disabled={busy}
                  required
                />
                <select
                  aria-label="Роль участника"
                  value={newPartKind}
                  onChange={(e) => setNewPartKind(e.target.value as ParticipantKind)}
                  disabled={busy}
                >
                  <option value="employee">Ответственный</option>
                  <option value="client">Клиент</option>
                  <option value="partner">Партнёр</option>
                </select>
                <button type="submit" className="btn primary" disabled={busy}>
                  <Plus size={16} strokeWidth={1.75} />
                  Добавить
                </button>
              </form>
            )}
            {participantsError ? (
              <div className="conflict-banner" role="alert">
                <span>{participantsError}</span>
                <button type="button" className="btn secondary" onClick={() => void loadOrderData(order.id)}>
                  Повторить
                </button>
              </div>
            ) : participants.length ? (
              <div className="data-list compact-list">
                {participants.map((part) => (
                  <div className="data-row space-between" key={`${part.kind}-${part.userId}`}>
                    <div>
                      <b>{part.userId}</b>
                      <small>
                        {part.kind === 'employee' ? 'Ответственный' : part.kind === 'client' ? 'Клиент' : 'Партнёр'}
                      </small>
                    </div>
                    {hasPerm('orders.participants.manage') && !order.archived && (
                      <button
                        type="button"
                        className="icon-btn"
                        aria-label={`Удалить участника ${part.userId}`}
                        onClick={() =>
                          void handleSaveParticipants(
                            participants.filter((x) => !(x.userId === part.userId && x.kind === part.kind))
                          )
                        }
                        disabled={busy}
                      >
                        <Trash2 size={16} strokeWidth={1.75} />
                      </button>
                    )}
                  </div>
                ))}
              </div>
            ) : (
              <div className="empty">
                <Users size={24} strokeWidth={1.75} />
                <b>Участники не назначены</b>
              </div>
            )}
          </div>
        )}
      </section>

      <ConfirmDialog
        open={confirmArchive}
        title="Архивировать заказ?"
        description={`Заказ ${order.number} будет перенесён в раздел «Архив». История, материалы и журнал сохранятся.`}
        confirmLabel="Архивировать"
        danger
        busy={busy}
        onConfirm={() => void handleArchive()}
        onCancel={() => setConfirmArchive(false)}
      />

      <ConfirmDialog
        open={Boolean(deleteFileTarget)}
        title="Удалить файл?"
        description={`Файл «${deleteFileTarget?.currentVersion.name || ''}» будет скрыт из списка (логическое удаление). Его можно восстановить позже.`}
        confirmLabel="Удалить"
        danger
        busy={busy}
        onConfirm={() => void handleDeleteFile()}
        onCancel={() => setDeleteFileTarget(null)}
      />

      {orderActionDialog && (
        <div
          className="modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="order-action-dialog-title"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget && !busy) setOrderActionDialog(null);
          }}
        >
          <form
            className="modal confirm-modal"
            onSubmit={(e) => {
              e.preventDefault();
              if (!orderActionReason.trim()) {
                onError(new Error('Укажите причину действия.'));
                return;
              }
              void handleOrderTransition(orderActionDialog, orderActionReason);
            }}
          >
            <div className="modal-head">
              <h2 id="order-action-dialog-title">
                {orderActionDialog === 'cancel' ? 'Отменить заказ?' : 'Вернуть заказ в работу?'}
              </h2>
              <button
                type="button"
                className="icon-btn"
                aria-label="Закрыть"
                onClick={() => setOrderActionDialog(null)}
                disabled={busy}
              >
                <X size={16} strokeWidth={1.75} />
              </button>
            </div>
            <p className="confirm-text">
              {orderActionDialog === 'cancel'
                ? `Заказ ${order.number} будет переведён в состояние «Отменён». Укажите причину отмены.`
                : `Заказ ${order.number} будет возвращён в работу на доработку. Укажите причину возврата.`}
            </p>
            <div className="field-col">
              <label htmlFor="order-action-reason">Причина *</label>
              <input
                id="order-action-reason"
                value={orderActionReason}
                onChange={(e) => setOrderActionReason(e.target.value)}
                placeholder="Укажите причину…"
                disabled={busy}
                required
              />
            </div>
            <div className="modal-actions">
              <button type="button" className="btn secondary" onClick={() => setOrderActionDialog(null)} disabled={busy}>
                Отмена
              </button>
              <button
                type="submit"
                className={`btn ${orderActionDialog === 'cancel' ? 'danger' : 'primary'}`}
                disabled={busy || !orderActionReason.trim()}
              >
                {orderActionDialog === 'cancel' ? 'Подтвердить отмену' : 'Вернуть в работу'}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
