import { Pause, Play, RotateCcw, Trash2, UploadCloud } from 'lucide-react';
import type { TransferItem, TransferState } from '../types';
import { formatBytes } from '../utils/format';

interface TransferPanelProps {
  transfers: TransferItem[];
  onPause: (id: string) => void;
  onResume: (id: string) => void;
  onCancel: (id: string) => void;
  onClearDone: () => void;
}

const stateLabels: Record<TransferState, string> = {
  queued: 'В очереди',
  uploading: 'Загрузка',
  paused: 'На паузе',
  error: 'Ошибка',
  done: 'Готово'
};

const stateTones: Record<TransferState, string> = {
  queued: 'neutral',
  uploading: 'info',
  paused: 'warning',
  error: 'error',
  done: 'success'
};

export default function TransferPanel({ transfers, onPause, onResume, onCancel, onClearDone }: TransferPanelProps) {
  if (!transfers.length) return null;
  const hasDone = transfers.some((t) => t.state === 'done');
  const queuedCount = transfers.filter((t) => t.state === 'queued' || t.state === 'uploading').length;

  return (
    <section className="panel transfer-panel" aria-live="polite">
      <div className="panel-head">
        <div>
          <h2>Очередь загрузки файлов ({transfers.length})</h2>
          <small>
            {queuedCount > 0 ? `В очереди и загрузке: ${queuedCount} · ` : ''}
            Потоковая передача с проверкой контрольной суммы SHA-256
          </small>
        </div>
        {hasDone && (
          <button type="button" className="btn secondary" onClick={onClearDone}>
            Очистить завершённые
          </button>
        )}
      </div>
      <div className="transfer-list">
        {transfers.map((item) => {
          const pct = item.size > 0 ? Math.min(100, Math.round((item.uploaded / item.size) * 100)) : 0;
          return (
            <div className="transfer-row" key={item.id}>
              <div className="transfer-main">
                <div className="transfer-top">
                  <span className="transfer-name">
                    <UploadCloud size={16} strokeWidth={1.75} />
                    <b>{item.name}</b>
                  </span>
                  <span className={`status status--${stateTones[item.state]}`}>
                    <i />
                    {stateLabels[item.state]}
                    {item.state === 'uploading' || item.state === 'paused' ? ` · ${pct}%` : ''}
                  </span>
                </div>
                <div className="transfer-meta">
                  <span>
                    {formatBytes(item.uploaded)} из {formatBytes(item.size)}
                  </span>
                  {item.error && <span className="transfer-err">{item.error}</span>}
                </div>
                <div className="progress-track" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
                  <div className={`progress-fill progress-fill--${stateTones[item.state]}`} style={{ width: `${pct}%` }} />
                </div>
              </div>
              <div className="transfer-actions">
                {item.state === 'uploading' && (
                  <button type="button" className="btn secondary" onClick={() => onPause(item.id)}>
                    <Pause size={16} strokeWidth={1.75} />
                    Приостановить
                  </button>
                )}
                {item.state === 'paused' && (
                  <button type="button" className="btn primary" onClick={() => onResume(item.id)}>
                    <Play size={16} strokeWidth={1.75} />
                    Продолжить
                  </button>
                )}
                {item.state === 'error' && (
                  <button type="button" className="btn primary" onClick={() => onResume(item.id)}>
                    <RotateCcw size={16} strokeWidth={1.75} />
                    Повторить
                  </button>
                )}
                {item.state !== 'done' && (
                  <button type="button" className="btn secondary" aria-label={`Отменить ${item.name}`} onClick={() => onCancel(item.id)}>
                    <Trash2 size={16} strokeWidth={1.75} />
                    Отменить
                  </button>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
