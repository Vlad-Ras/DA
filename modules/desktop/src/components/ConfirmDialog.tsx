import { useEffect, useRef } from 'react';
import { AlertTriangle, X } from 'lucide-react';
import { useFocusTrap } from '../utils/focusTrap';

interface ConfirmDialogProps {
  open: boolean;
  title: string;
  description: string;
  confirmLabel: string;
  danger?: boolean;
  busy?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

export default function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel,
  danger = false,
  busy = false,
  onConfirm,
  onCancel
}: ConfirmDialogProps) {
  const modalRef = useRef<HTMLElement | null>(null);
  useFocusTrap(open, modalRef);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !busy) onCancel();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, busy, onCancel]);

  if (!open) return null;

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="confirm-dialog-title"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && !busy) onCancel();
      }}
    >
      <section className="modal confirm-modal" ref={modalRef}>
        <div className="modal-head">
          <div className="confirm-head-row">
            <span className={`confirm-icon ${danger ? 'danger' : ''}`}>
              <AlertTriangle size={18} strokeWidth={1.75} />
            </span>
            <h2 id="confirm-dialog-title">{title}</h2>
          </div>
          <button type="button" className="icon-btn" aria-label="Закрыть" onClick={onCancel} disabled={busy}>
            <X size={16} strokeWidth={1.75} />
          </button>
        </div>
        <p className="confirm-text">{description}</p>
        <div className="modal-actions">
          <button type="button" className="btn secondary" onClick={onCancel} disabled={busy}>
            Отмена
          </button>
          <button type="button" className={`btn ${danger ? 'danger' : 'primary'}`} onClick={onConfirm} disabled={busy}>
            {confirmLabel}
          </button>
        </div>
      </section>
    </div>
  );
}
