import { useEffect, useRef, useState } from 'react';
import { Archive, ArrowDown, ArrowUp, CheckCircle2, Plus, Save, Trash2, X } from 'lucide-react';
import type { ApiClient } from '../api/client';
import type { StageInput, Workflow } from '../types';
import { useFocusTrap } from '../utils/focusTrap';
import ConfirmDialog from './ConfirmDialog';

interface WorkflowsModalProps {
  open: boolean;
  api: ApiClient;
  workflows: Workflow[];
  canWrite: boolean;
  onClose: () => void;
  onChanged: (notice: string) => Promise<void>;
  onError: (error: unknown) => void;
}

export default function WorkflowsModal({
  open,
  api,
  workflows,
  canWrite,
  onClose,
  onChanged,
  onError
}: WorkflowsModalProps) {
  const modalRef = useRef<HTMLElement | null>(null);
  const [selectedId, setSelectedId] = useState<string>('new');
  const [etag, setEtag] = useState<string | null>(null);
  const [name, setName] = useState('');
  const [archived, setArchived] = useState(false);
  const [stages, setStages] = useState<StageInput[]>([
    { name: 'Подготовка макета', externalStatus: 'В работе', position: 0 }
  ]);
  const [busy, setBusy] = useState(false);
  const [confirmArchive, setConfirmArchive] = useState(false);

  useFocusTrap(open && !confirmArchive, modalRef);

  const activeCount = workflows.filter((w) => !w.archived).length;
  const canArchiveSelected = canWrite && selectedId !== 'new' && !archived && activeCount > 1;

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !busy && !confirmArchive) onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, busy, confirmArchive, onClose]);

  useEffect(() => {
    if (!open) return;
    if (workflows.length && selectedId === 'new' && !name) {
      const preferred = workflows.find((w) => !w.archived) || workflows[0];
      void selectWorkflow(preferred.id);
    }
  }, [open, workflows]);

  async function selectWorkflow(id: string) {
    if (id === 'new') {
      setSelectedId('new');
      setEtag(null);
      setName('');
      setArchived(false);
      setStages([{ name: 'Приём макета', externalStatus: 'В работе', position: 0 }]);
      return;
    }
    setBusy(true);
    try {
      const res = await api.getWorkflow(id);
      setSelectedId(res.data.id);
      setEtag(res.etag);
      setName(res.data.name);
      setArchived(res.data.archived);
      setStages(
        [...res.data.stages]
          .sort((a, b) => a.position - b.position)
          .map((s, idx) => ({ id: s.id, name: s.name, externalStatus: s.externalStatus, position: idx }))
      );
    } catch (error) {
      onError(error);
    } finally {
      setBusy(false);
    }
  }

  function addStage() {
    setStages((prev) => [...prev, { name: '', externalStatus: 'В работе', position: prev.length }]);
  }

  function updateStage(index: number, patch: Partial<StageInput>) {
    setStages((prev) => prev.map((item, i) => (i === index ? { ...item, ...patch } : item)));
  }

  function moveStage(index: number, delta: number) {
    setStages((prev) => {
      const target = index + delta;
      if (target < 0 || target >= prev.length) return prev;
      const next = [...prev];
      const [moved] = next.splice(index, 1);
      next.splice(target, 0, moved);
      return next.map((s, pos) => ({ ...s, position: pos }));
    });
  }

  function removeStage(index: number) {
    setStages((prev) => prev.filter((_, i) => i !== index).map((s, pos) => ({ ...s, position: pos })));
  }

  async function saveWorkflow(e: React.FormEvent) {
    e.preventDefault();
    if (!canWrite || archived) return;
    const cleaned = stages
      .map((s, pos) => ({
        ...(s.id ? { id: s.id } : {}),
        name: s.name.trim(),
        externalStatus: s.externalStatus.trim(),
        position: pos
      }))
      .filter((s) => s.name && s.externalStatus);
    if (!name.trim() || !cleaned.length) {
      onError(new Error('Укажите название шаблона и хотя бы один заполненный этап.'));
      return;
    }
    setBusy(true);
    try {
      if (selectedId === 'new') {
        const res = await api.createWorkflow(name.trim(), cleaned);
        setSelectedId(res.data.id);
        setEtag(res.etag);
        setArchived(res.data.archived);
        await onChanged(`Шаблон «${res.data.name}» создан.`);
      } else {
        if (!etag) throw new Error('Не получен ETag шаблона. Переоткройте шаблон.');
        const res = await api.updateWorkflow(selectedId, { name: name.trim(), stages: cleaned }, etag);
        setEtag(res.etag);
        await onChanged(`Шаблон «${res.data.name}» обновлён.`);
      }
    } catch (error) {
      onError(error);
    } finally {
      setBusy(false);
    }
  }

  async function handlePublish() {
    if (selectedId === 'new' || !etag || archived) return;
    setBusy(true);
    try {
      const res = await api.publishWorkflow(selectedId, etag);
      const fresh = await api.getWorkflow(selectedId);
      setEtag(fresh.etag);
      await onChanged(`Опубликована версия ${res.data.version} шаблона «${res.data.name}».`);
    } catch (error) {
      onError(error);
    } finally {
      setBusy(false);
    }
  }

  async function handleArchive() {
    if (selectedId === 'new' || !etag) return;
    setBusy(true);
    try {
      const res = await api.archiveWorkflow(selectedId, etag);
      setArchived(res.data.archived);
      setEtag(res.etag);
      setConfirmArchive(false);
      await onChanged(`Шаблон «${res.data.name}» перенесён в архив.`);
    } catch (error) {
      onError(error);
    } finally {
      setBusy(false);
    }
  }

  if (!open) return null;

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="workflows-modal-title"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && !busy && !confirmArchive) onClose();
      }}
    >
      <section className="modal wide-modal" ref={modalRef}>
        <div className="modal-head">
          <div>
            <h2 id="workflows-modal-title">Настройка этапов</h2>
            <p>Шаблоны публикуются в неизменяемые версии и назначаются заказам без изменения истории существующих заказов.</p>
          </div>
          <button type="button" className="icon-btn" aria-label="Закрыть" onClick={onClose}>
            <X size={16} strokeWidth={1.75} />
          </button>
        </div>

        <div className="workflow-layout">
          <div className="workflow-sidebar">
            {canWrite && (
              <button
                type="button"
                className={`wf-item ${selectedId === 'new' ? 'active' : ''}`}
                onClick={() => void selectWorkflow('new')}
              >
                <Plus size={16} strokeWidth={1.75} />
                Новый шаблон
              </button>
            )}
            {workflows.map((wf) => (
              <button
                type="button"
                key={wf.id}
                className={`wf-item ${selectedId === wf.id ? 'active' : ''}`}
                onClick={() => void selectWorkflow(wf.id)}
              >
                <span>{wf.name}</span>
                {wf.archived && <span className="status status--neutral">Архив</span>}
              </button>
            ))}
          </div>

          <form className="workflow-editor" onSubmit={saveWorkflow}>
            {archived && (
              <div className="conflict-banner" role="status">
                <span>Шаблон находится в архиве и доступен только для просмотра. Он не предлагается для новых заказов.</span>
              </div>
            )}

            <label htmlFor="wf-name">Название шаблона *</label>
            <input
              id="wf-name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              disabled={!canWrite || archived || busy}
              required
              maxLength={128}
            />

            <div className="wf-stages-head">
              <b>Этапы (в порядке выполнения)</b>
              {canWrite && !archived && (
                <button type="button" className="btn secondary" onClick={addStage} disabled={busy}>
                  <Plus size={16} strokeWidth={1.75} />
                  Добавить этап
                </button>
              )}
            </div>

            <div className="wf-stages-list">
              {stages.map((st, idx) => (
                <div className="wf-stage-row" key={st.id || idx}>
                  <span className="wf-pos">{idx + 1}</span>
                  <input
                    aria-label={`Название этапа ${idx + 1}`}
                    placeholder="Название этапа"
                    value={st.name}
                    onChange={(e) => updateStage(idx, { name: e.target.value })}
                    disabled={!canWrite || archived || busy}
                    required
                  />
                  <input
                    aria-label={`Статус для клиента ${idx + 1}`}
                    placeholder="Отображаемый статус"
                    value={st.externalStatus}
                    onChange={(e) => updateStage(idx, { externalStatus: e.target.value })}
                    disabled={!canWrite || archived || busy}
                    required
                  />
                  {canWrite && !archived && (
                    <div className="wf-stage-btns">
                      <button
                        type="button"
                        className="icon-btn"
                        aria-label="Переместить выше"
                        disabled={idx === 0 || busy}
                        onClick={() => moveStage(idx, -1)}
                      >
                        <ArrowUp size={16} strokeWidth={1.75} />
                      </button>
                      <button
                        type="button"
                        className="icon-btn"
                        aria-label="Переместить ниже"
                        disabled={idx === stages.length - 1 || busy}
                        onClick={() => moveStage(idx, 1)}
                      >
                        <ArrowDown size={16} strokeWidth={1.75} />
                      </button>
                      <button
                        type="button"
                        className="icon-btn"
                        aria-label="Удалить этап"
                        disabled={stages.length <= 1 || busy}
                        onClick={() => removeStage(idx)}
                      >
                        <Trash2 size={16} strokeWidth={1.75} />
                      </button>
                    </div>
                  )}
                </div>
              ))}
            </div>

            {canWrite && selectedId !== 'new' && !archived && activeCount <= 1 && (
              <div className="muted-note">Единственный активный шаблон нельзя архивировать — сначала создайте новый.</div>
            )}

            <div className="modal-actions">
              {canArchiveSelected && (
                <button
                  type="button"
                  className="btn danger-outline"
                  onClick={() => setConfirmArchive(true)}
                  disabled={busy}
                >
                  <Archive size={16} strokeWidth={1.75} />
                  Архивировать
                </button>
              )}
              {canWrite && selectedId !== 'new' && !archived && (
                <button type="button" className="btn secondary" onClick={() => void handlePublish()} disabled={busy}>
                  <CheckCircle2 size={16} strokeWidth={1.75} />
                  Опубликовать версию
                </button>
              )}
              <button type="button" className="btn secondary" onClick={onClose}>
                Закрыть
              </button>
              {canWrite && !archived && (
                <button type="submit" className="btn primary" disabled={busy}>
                  <Save size={16} strokeWidth={1.75} />
                  Сохранить
                </button>
              )}
            </div>
          </form>
        </div>
      </section>

      <ConfirmDialog
        open={confirmArchive}
        title="Архивировать шаблон этапов?"
        description="Шаблон останется доступным для просмотра в списке, но перестанет выбираться для новых заказов. История существующих заказов сохранится."
        confirmLabel="Архивировать"
        danger
        busy={busy}
        onConfirm={() => void handleArchive()}
        onCancel={() => setConfirmArchive(false)}
      />
    </div>
  );
}
