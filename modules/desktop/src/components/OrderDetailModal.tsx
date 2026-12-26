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
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Send,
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
  FileVersion,
  HistoryItem,
  LocalOpenedFile,
  MaterialSource,
  Order,
  Participant,
  ParticipantKind,
  StageInput,
  Visibility,
  WorkflowStage
} from '../types';
import { useFocusTrap } from '../utils/focusTrap';
import { formatBytes, formatDate, formatDateTime, visibilityLabel } from '../utils/format';
import ConfirmDialog from './ConfirmDialog';
import Status from './Status';

type TabId = 'overview' | 'materials' | 'comments' | 'history' | 'participants';

interface OrderDetailModalProps {
  open: boolean;
  api: ApiClient;
  order: Order | null;
  etag: string | null;
  permissions: string[];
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
  permissions,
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
  const [tab, setTab] = useState<TabId>('overview');
  const [busy, setBusy] = useState(false);
  const [conflict, setConflict] = useState(false);
  const [stages, setStages] = useState<WorkflowStage[]>([]);
  const [stagesEtag, setStagesEtag] = useState<string | null>(null);
  const [editingStages, setEditingStages] = useState(false);
  const [draftStages, setDraftStages] = useState<StageInput[]>([]);
  const [comments, setComments] = useState<CommentItem[]>([]);
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const [participants, setParticipants] = useState<Participant[]>([]);
  const [participantsEtag, setParticipantsEtag] = useState<string | null>(null);
  const [files, setFiles] = useState<ApiFile[]>([]);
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

  useFocusTrap(open && !confirmArchive && !deleteFileTarget, modalRef);

  const hasPerm = (code: string) => !permissions.length || permissions.includes(code);

  const syncForm = useCallback((o: Order) => {
    setEditTitle(o.title);
    setEditSource(o.source || '');
    setEditDeadline(o.deadline ? o.deadline.slice(0, 10) : '');
    setEditDescription(o.description || '');
  }, []);

  const loadOrderData = useCallback(
    async (orderId: string) => {
      setBusy(true);
      setConflict(false);
      try {
        const [fresh, stRes, cRes, hRes, pRes, fRes] = await Promise.all([
          api.getOrder(orderId),
          api.listOrderStages(orderId).catch(() => ({ data: { data: [], totalItems: 0, page: 1, pageSize: 100 }, etag: null })),
          api.listOrderComments(orderId).catch(() => ({ data: [], totalItems: 0, page: 1, pageSize: 100 })),
          api.listOrderHistory(orderId).catch(() => ({ data: [], totalItems: 0, page: 1, pageSize: 100 })),
          api.listOrderParticipants(orderId).catch(() => ({ data: { data: [], totalItems: 0, page: 1, pageSize: 100 }, etag: null })),
          api.listFiles({ orderId, deleted: false }).catch(() => ({ data: [], totalItems: 0, page: 1, pageSize: 100 }))
        ]);
        onOrderUpdated(fresh.data, fresh.etag);
        syncForm(fresh.data);
        const sortedStages = [...stRes.data.data].sort((a, b) => a.position - b.position);
        setStages(sortedStages);
        setStagesEtag(stRes.etag);
        setEditingStages(false);
        setComments(cRes.data);
        setHistory(hRes.data);
        setParticipants(pRes.data.data);
        setParticipantsEtag(pRes.etag);
        setFiles(fRes.data);
      } catch (error) {
        onError(error);
      } finally {
        setBusy(false);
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
          source: editSource.trim() || undefined,
          deadline: editDeadline ? new Date(`${editDeadline}T12:00:00.000Z`).toISOString() : null
        },
        etag
      );
      setConflict(false);
      onOrderUpdated(res.data, res.etag, `Заказ ${res.data.number} сохранён.`);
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
      onOrderUpdated(res.data, res.etag, `Заказ ${res.data.number} перенесён в архив.`);
    } catch (error) {
      handleMutationError(error);
    } finally {
      setBusy(false);
    }
  }

  async function handleStageChange(stageId: string) {
    if (!order || !etag || order.currentStageId === stageId) return;
    setBusy(true);
    try {
      const res = await api.changeOrderStage(order.id, stageId, etag);
      setConflict(false);
      onOrderUpdated(res.data, res.etag, `Этап заказа ${res.data.number} обновлён.`);
      const hRes = await api.listOrderHistory(order.id);
      setHistory(hRes.data);
    } catch (error) {
      handleMutationError(error);
    } finally {
      setBusy(false);
    }
  }

  function startEditOrderStages() {
    setDraftStages(
      stages.map((s, idx) => ({ id: s.id, name: s.name, externalStatus: s.externalStatus, position: idx }))
    );
    setEditingStages(true);
  }

  async function saveOrderStages() {
    if (!order || !stagesEtag) return;
    const cleaned = draftStages
      .map((s, pos) => ({
        ...(s.id ? { id: s.id } : {}),
        name: s.name.trim(),
        externalStatus: s.externalStatus.trim(),
        position: pos
      }))
      .filter((s) => s.name && s.externalStatus);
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
      onOrderUpdated(order, etag, 'Этапы заказа обновлены.');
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
    if (!uid) return;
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

  const currentStageIndex = stages.findIndex((s) => s.id === order.currentStageId);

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
              <Status value={order.archived ? 'Архив' : order.externalStatus} />
            </div>
            <p>
              Заказ {order.number} · Срок: {formatDate(order.deadline)} · Обновлён: {formatDateTime(order.updatedAt)}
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
            <div className="stage-section">
              <div className="wf-stages-head">
                <div className="section-label">Этапы заказа</div>
                {!order.archived && hasPerm('orders.stages.manage') && !editingStages && (
                  <button type="button" className="btn secondary" onClick={startEditOrderStages} disabled={busy}>
                    <SlidersHorizontal size={16} strokeWidth={1.75} />
                    Настроить этапы
                  </button>
                )}
              </div>

              {!editingStages ? (
                stages.length ? (
                  <div className="stage-stepper">
                    {stages.map((st, idx) => {
                      const isCurrent = st.id === order.currentStageId;
                      const isCompleted = currentStageIndex >= 0 && idx < currentStageIndex;
                      return (
                        <button
                          type="button"
                          key={st.id}
                          className={`stage-chip ${isCurrent ? 'current' : ''} ${isCompleted ? 'completed' : ''}`}
                          disabled={busy || order.archived || isCurrent || !hasPerm('orders.stages.manage')}
                          onClick={() => void handleStageChange(st.id)}
                        >
                          <span className="stage-index">{isCompleted ? <Check size={14} strokeWidth={2} /> : idx + 1}</span>
                          <span className="stage-texts">
                            <b>{st.name}</b>
                            <small>{st.externalStatus}</small>
                          </span>
                        </button>
                      );
                    })}
                  </div>
                ) : (
                  <div className="muted-note">Этапы заказа не заданы.</div>
                )
              ) : (
                <div className="versions-box">
                  <div className="wf-stages-list">
                    {draftStages.map((st, idx) => {
                      const isCurrent = Boolean(st.id && st.id === order.currentStageId);
                      return (
                        <div className="wf-stage-row" key={st.id || idx}>
                          <span className="wf-pos">{idx + 1}</span>
                          <input
                            aria-label={`Этап заказа ${idx + 1}`}
                            value={st.name}
                            onChange={(e) =>
                              setDraftStages((prev) => prev.map((x, i) => (i === idx ? { ...x, name: e.target.value } : x)))
                            }
                            placeholder="Название этапа"
                          />
                          <input
                            aria-label={`Статус этапа ${idx + 1}`}
                            value={st.externalStatus}
                            onChange={(e) =>
                              setDraftStages((prev) => prev.map((x, i) => (i === idx ? { ...x, externalStatus: e.target.value } : x)))
                            }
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
                                  return next.map((item, pos) => ({ ...item, position: pos }));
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
                                  return next.map((item, pos) => ({ ...item, position: pos }));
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
                                setDraftStages((prev) => prev.filter((_, i) => i !== idx).map((item, pos) => ({ ...item, position: pos })))
                              }
                            >
                              <Trash2 size={16} strokeWidth={1.75} />
                            </button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                  <div className="modal-actions">
                    <button
                      type="button"
                      className="btn secondary"
                      onClick={() =>
                        setDraftStages((prev) => [...prev, { name: '', externalStatus: 'В работе', position: prev.length }])
                      }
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
                <input id="edit-order-client" value={order.clientId} disabled />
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

            {files.length ? (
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
                            Версия {file.currentVersion.number} · {formatBytes(file.currentVersion.size)} ·{' '}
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

            {comments.length ? (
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
            {history.length ? (
              <div className="data-list compact-list">
                {history.map((item) => (
                  <div className="data-row" key={item.id}>
                    <History size={18} strokeWidth={1.75} />
                    <div>
                      <b>
                        {item.fromStageName ? `${item.fromStageName} → ${item.stageName}` : `Начальный этап: ${item.stageName}`}
                      </b>
                      <small>
                        Статус: {item.toExternalStatus} · {formatDateTime(item.createdAt)}
                      </small>
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="empty">
                <History size={24} strokeWidth={1.75} />
                <b>История переходов пуста</b>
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
            {participants.length ? (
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
    </div>
  );
}
