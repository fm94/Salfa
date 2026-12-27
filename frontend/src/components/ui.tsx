/* Small UI primitives: buttons, inputs, modal, toasts, badges, segmented control. */

import { useEffect, useRef, useState, type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes } from 'react';
import { createPortal } from 'react-dom';
import { AlertTriangle, CheckCircle2, Info, Loader2, X, type LucideIcon } from 'lucide-react';
import { cls } from '../lib/format';
import { useStore } from '../lib/store';

/* ---------------------------------------------------------------- buttons */

type BtnVariant = 'primary' | 'secondary' | 'ghost' | 'danger' | 'subtle' | 'outline';
type BtnSize = 'xs' | 'sm' | 'md' | 'lg';

export function Button({
  variant = 'secondary', size = 'sm', loading, icon: Icon, children, className, disabled, ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: BtnVariant; size?: BtnSize; loading?: boolean; icon?: LucideIcon }) {
  return (
    <button className={cls('btn', `btn--${variant}`, `btn--${size}`, className)} disabled={disabled || loading} {...rest}>
      {loading ? <Loader2 size={14} className="spin" /> : Icon ? <Icon size={size === 'lg' ? 16 : 14} /> : null}
      {children != null && <span>{children}</span>}
    </button>
  );
}

export function IconButton({
  icon: Icon, label, active, tone, size = 16, className, ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { icon: LucideIcon; label: string; active?: boolean; tone?: 'danger' | 'accent'; size?: number }) {
  return (
    <button className={cls('iconbtn', active && 'is-active', tone && `iconbtn--${tone}`, className)} title={label} aria-label={label} {...rest}>
      <Icon size={size} />
    </button>
  );
}

/* ---------------------------------------------------------------- inputs */

export function Input({ className, invalid, ...rest }: InputHTMLAttributes<HTMLInputElement> & { invalid?: boolean }) {
  return <input className={cls('input', invalid && 'is-invalid', className)} {...rest} />;
}

export function Textarea({ className, ...rest }: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <textarea className={cls('textarea', className)} {...rest} />;
}

export function Select({ className, children, ...rest }: SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <span className={cls('select-wrap', className)}>
      <select className="select" {...rest}>{children}</select>
    </span>
  );
}

export function Switch({ checked, onChange, label, disabled, title, testId }: { checked: boolean; onChange: (v: boolean) => void; label?: string; disabled?: boolean; title?: string; testId?: string }) {
  return (
    <button
      type="button" role="switch" aria-checked={checked} aria-label={label} disabled={disabled} title={title} data-testid={testId}
      className={cls('switch', checked && 'is-on')} onClick={() => onChange(!checked)}
    >
      <span className="switch__thumb" />
    </button>
  );
}

export function Field({ label, hint, children, className }: { label: string; hint?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <label className={cls('field', className)}>
      <span className="field__label">{label}</span>
      {children}
      {hint && <span className="field__hint">{hint}</span>}
    </label>
  );
}

export function Segmented<T extends string>({ options, value, onChange, size = 'sm' }: { options: { value: T; label: string; icon?: LucideIcon; title?: string; testId?: string }[]; value: T; onChange: (v: T) => void; size?: 'xs' | 'sm' | 'md' }) {
  return (
    <div className={cls('segmented', `segmented--${size}`)} role="tablist">
      {options.map((o) => (
        <button
          key={o.value} type="button" role="tab" aria-selected={value === o.value} title={o.title || o.label}
          className={cls('segmented__item', value === o.value && 'is-active')} onClick={() => onChange(o.value)}
          data-testid={o.testId} data-value={o.value}
        >
          {o.icon ? <o.icon size={13} /> : null}
          <span>{o.label}</span>
        </button>
      ))}
    </div>
  );
}

/* ---------------------------------------------------------------- display */

export function Badge({ tone = 'neutral', children, className, title }: { tone?: 'neutral' | 'accent' | 'green' | 'red' | 'amber' | 'blue' | 'violet'; children: ReactNode; className?: string; title?: string }) {
  return <span className={cls('badge', `badge--${tone}`, className)} title={title}>{children}</span>;
}

export function Spinner({ size = 14, className }: { size?: number; className?: string }) {
  return <Loader2 size={size} className={cls('spin', className)} />;
}

export function Kbd({ children }: { children: ReactNode }) {
  return <kbd className="kbd">{children}</kbd>;
}

export function EmptyState({ icon: Icon, title, hint, action }: { icon: LucideIcon; title: string; hint?: ReactNode; action?: ReactNode }) {
  return (
    <div className="empty">
      <div className="empty__icon"><Icon size={26} strokeWidth={1.6} /></div>
      <div className="empty__title">{title}</div>
      {hint && <div className="empty__hint">{hint}</div>}
      {action && <div className="empty__action">{action}</div>}
    </div>
  );
}

export function PageHeader({ title, subtitle, actions, icon: Icon }: { title: string; subtitle?: ReactNode; actions?: ReactNode; icon?: LucideIcon }) {
  return (
    <header className="page-header">
      <div className="page-header__text">
        <h1 className="page-header__title">{Icon ? <Icon size={20} /> : null}{title}</h1>
        {subtitle && <div className="page-header__sub">{subtitle}</div>}
      </div>
      {actions && <div className="page-header__actions">{actions}</div>}
    </header>
  );
}

export function SectionCard({ title, description, actions, children, className }: { title?: ReactNode; description?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={cls('card', className)}>
      {(title || actions) && (
        <div className="card__head">
          <div>
            {title && <div className="card__title">{title}</div>}
            {description && <div className="card__desc">{description}</div>}
          </div>
          {actions && <div className="card__actions">{actions}</div>}
        </div>
      )}
      <div className="card__body">{children}</div>
    </section>
  );
}

/* ---------------------------------------------------------------- modal */

export function Modal({ open, onClose, title, subtitle, children, footer, width = 560, className }: {
  open: boolean; onClose: () => void; title: ReactNode; subtitle?: ReactNode; children: ReactNode; footer?: ReactNode; width?: number; className?: string;
}) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [open, onClose]);
  if (!open) return null;
  return createPortal(
    <div className="modal-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className={cls('modal', className)} style={{ width }} role="dialog" aria-modal="true">
        <div className="modal__head">
          <div>
            <div className="modal__title">{title}</div>
            {subtitle && <div className="modal__sub">{subtitle}</div>}
          </div>
          <button className="iconbtn" onClick={onClose} aria-label="Close"><X size={16} /></button>
        </div>
        <div className="modal__body">{children}</div>
        {footer && <div className="modal__foot">{footer}</div>}
      </div>
    </div>,
    document.body,
  );
}

/* ---------------------------------------------------------------- toasts */

export function Toasts() {
  const toasts = useStore((s) => s.toasts);
  const dismiss = useStore((s) => s.dismissToast);
  if (!toasts.length) return null;
  return createPortal(
    <div className="toasts">
      {toasts.map((t) => {
        const Icon = t.kind === 'error' ? AlertTriangle : t.kind === 'success' ? CheckCircle2 : Info;
        return (
          <div key={t.id} className={cls('toast', `toast--${t.kind}`)}>
            <Icon size={16} className="toast__icon" />
            <div className="toast__body">
              <div className="toast__title">{t.title}</div>
              {t.detail && <div className="toast__detail">{t.detail}</div>}
            </div>
            <button className="iconbtn" onClick={() => dismiss(t.id)} aria-label="Dismiss"><X size={13} /></button>
          </div>
        );
      })}
    </div>,
    document.body,
  );
}

/* ---------------------------------------------------------------- popover */

export function useDismissable<T extends HTMLElement>(open: boolean, onClose: () => void) {
  const ref = useRef<T>(null);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onClose();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [open, onClose]);
  return ref;
}

export function InlineError({ children }: { children: ReactNode }) {
  if (!children) return null;
  return <div className="inline-error"><AlertTriangle size={14} /><span>{children}</span></div>;
}

export function InlineOk({ children }: { children: ReactNode }) {
  return <div className="inline-ok"><CheckCircle2 size={14} /><span>{children}</span></div>;
}

/* copy helper */
export function CopyButton({ text, label = 'Copy' }: { text: string; label?: string }) {
  const [done, setDone] = useState(false);
  return (
    <button
      type="button" className="btn btn--ghost btn--xs"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
          setDone(true);
          setTimeout(() => setDone(false), 1200);
        } catch { /* clipboard unavailable */ }
      }}
    >
      {done ? 'Copied' : label}
    </button>
  );
}
