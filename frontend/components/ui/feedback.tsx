import type { ReactNode } from 'react';

/** Alert banner. Pass `onDismiss` to render a close button. */
export function ErrorBanner({ title, children, onDismiss }: { title?: string; children: ReactNode; onDismiss?: () => void }) {
  return <div className="error-banner" role="alert">
    {title && <strong>{title}</strong>}
    <span>{children}</span>
    {onDismiss && <button type="button" aria-label="Dismiss error" onClick={onDismiss}>×</button>}
  </div>;
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return <section className="panel empty-results"><h3>{title}</h3>{children && <p>{children}</p>}</section>;
}

export function StatusDot({ state }: { state: 'ok' | 'bad' | 'warn' | 'idle' }) {
  return <i className={`status-dot ${state}`} aria-hidden="true" />;
}

export function KpiTile({ label, value, detail, tone = '' }: { label: string; value: string; detail?: string; tone?: '' | 'positive' | 'negative' }) {
  return <article className="kpi"><span>{label}</span><strong className={tone}>{value}</strong>{detail && <small>{detail}</small>}</article>;
}
