import {
  useEffect,
  useRef,
  type ButtonHTMLAttributes,
  type InputHTMLAttributes,
  type ReactNode,
  type SelectHTMLAttributes,
  type TextareaHTMLAttributes,
} from "react";
export {
  Archive,
  ArrowLeft,
  ChevronLeft,
  ChevronRight,
  ClipboardList,
  Eye,
  EyeOff,
  FileText,
  History,
  Inbox,
  Layers,
  LogOut,
  Menu,
  Plus,
  Search,
  Settings,
  UserRound,
  X,
} from "lucide-react";

type Tone = "neutral" | "info" | "warning" | "success" | "error";
type Variant = "primary" | "secondary" | "danger";

export function Button({
  variant = "secondary",
  className = "",
  type = "button",
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant }) {
  return (
    <button
      type={type}
      className={`da-button da-button--${variant} ${className}`}
      {...props}
    />
  );
}
export function Panel({
  children,
  className = "",
}: {
  children: ReactNode;
  className?: string;
}) {
  return <section className={`da-panel ${className}`}>{children}</section>;
}
export function Badge({
  tone = "neutral",
  children,
}: {
  tone?: Tone;
  children: ReactNode;
}) {
  return <span className={`da-badge da-tone-${tone}`}>{children}</span>;
}
export function Notice({
  tone = "info",
  children,
  title,
}: {
  tone?: Tone;
  children: ReactNode;
  title?: string;
}) {
  return (
    <div
      className={`da-notice da-tone-${tone}`}
      role={tone === "error" ? "alert" : "status"}
    >
      {title && <strong>{title}</strong>}
      <div>{children}</div>
    </div>
  );
}
export function EmptyState({
  title,
  children,
}: {
  title: string;
  children?: ReactNode;
}) {
  return (
    <div className="da-empty">
      <h3>{title}</h3>
      {children && <div>{children}</div>}
    </div>
  );
}
export function Loading({ children = "Загрузка…" }: { children?: ReactNode }) {
  return (
    <div className="da-loading" role="status" aria-live="polite">
      <span className="da-spinner" aria-hidden="true" />
      {children}
    </div>
  );
}

type FieldProps = {
  id: string;
  label: string;
  hint?: string;
  error?: string;
  required?: boolean;
};
function Field({
  id,
  label,
  hint,
  error,
  required,
  children,
}: FieldProps & { children: ReactNode }) {
  return (
    <div className="da-field">
      <label htmlFor={id}>
        {label}
        {required && <span aria-hidden="true"> *</span>}
      </label>
      {children}
      {hint && (
        <div className="da-hint" id={`${id}-hint`}>
          {hint}
        </div>
      )}
      {error && (
        <div className="da-field-error" id={`${id}-error`} role="alert">
          {error}
        </div>
      )}
    </div>
  );
}
function description(id: string, hint?: string, error?: string) {
  return (
    [hint && `${id}-hint`, error && `${id}-error`].filter(Boolean).join(" ") ||
    undefined
  );
}
export function InputField({
  id,
  label,
  hint,
  error,
  required,
  ...input
}: FieldProps &
  Omit<InputHTMLAttributes<HTMLInputElement>, "id" | "required">) {
  return (
    <Field {...{ id, label, hint, error, required }}>
      <input
        {...input}
        id={id}
        required={required}
        aria-invalid={Boolean(error)}
        aria-describedby={description(id, hint, error)}
      />
    </Field>
  );
}
export function SelectField({
  id,
  label,
  hint,
  error,
  required,
  children,
  ...select
}: FieldProps &
  Omit<SelectHTMLAttributes<HTMLSelectElement>, "id" | "required">) {
  return (
    <Field {...{ id, label, hint, error, required }}>
      <select
        {...select}
        id={id}
        required={required}
        aria-invalid={Boolean(error)}
        aria-describedby={description(id, hint, error)}
      >
        {children}
      </select>
    </Field>
  );
}
export function TextAreaField({
  id,
  label,
  hint,
  error,
  required,
  ...textarea
}: FieldProps &
  Omit<TextareaHTMLAttributes<HTMLTextAreaElement>, "id" | "required">) {
  return (
    <Field {...{ id, label, hint, error, required }}>
      <textarea
        {...textarea}
        id={id}
        required={required}
        aria-invalid={Boolean(error)}
        aria-describedby={description(id, hint, error)}
      />
    </Field>
  );
}

export function Dialog({
  open,
  title,
  children,
  onCancel,
  busy = false,
}: {
  open: boolean;
  title: string;
  children: ReactNode;
  onCancel: () => void;
  busy?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    if (open && !node.open) node.showModal();
    else if (!open && node.open) node.close();
    return () => {
      if (node.open) node.close();
    };
  }, [open]);
  return (
    <dialog
      ref={ref}
      className="da-dialog"
      aria-label={title}
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) onCancel();
      }}
    >
      <h2>{title}</h2>
      {children}
    </dialog>
  );
}
export function FileProgress({
  name,
  transferred,
  total,
  status,
}: {
  name: string;
  transferred: number;
  total?: number;
  status: string;
}) {
  return (
    <div className="da-file-progress">
      <strong>{name}</strong>
      <span>{status}</span>
      <progress
        aria-label={`Передача файла ${name}`}
        value={total && total > 0 ? Math.min(transferred, total) : undefined}
        max={total && total > 0 ? total : undefined}
      />
      <span className="da-hint">
        {total && total > 0
          ? `${Math.floor((Math.min(transferred, total) / total) * 100)}%`
          : "Объём уточняется"}
      </span>
    </div>
  );
}
export function Table({
  headers,
  children,
  caption,
}: {
  headers: string[];
  children: ReactNode;
  caption: string;
}) {
  return (
    <table className="da-table">
      <caption className="da-visually-hidden">{caption}</caption>
      <thead>
        <tr>
          {headers.map((header, i) => (
            <th scope="col" key={i}>
              {header}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>{children}</tbody>
    </table>
  );
}

export type NavigationItem = {
  id: string;
  label: string;
  icon: ReactNode;
  href: string;
};
export function Navigation({
  items,
  selected,
  onNavigate,
  label = "Основное меню",
}: {
  items: NavigationItem[];
  selected: string | undefined;
  onNavigate?: () => void;
  label?: string;
}) {
  return (
    <nav className="da-navigation" aria-label={label}>
      {items.map((item) => (
        <a
          key={item.id}
          href={item.href}
          title={item.label}
          aria-label={item.label}
          aria-current={selected === item.id ? "page" : undefined}
          onClick={onNavigate}
        >
          {item.icon}
          <span>{item.label}</span>
        </a>
      ))}
    </nav>
  );
}
