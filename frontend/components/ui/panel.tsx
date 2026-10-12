import type { ReactNode } from 'react';

/** Titled workspace panel. `actions` renders on the right side of the heading. */
export function Panel({ title, subtitle, actions, children, className = '', label }: {
  title?: ReactNode; subtitle?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string; label?: string;
}) {
  return <section className={`panel ${className}`.trim()} aria-label={label}>
    {(title || actions) && <div className="panel-heading">
      <div>{title && <h2>{title}</h2>}{subtitle && <p>{subtitle}</p>}</div>
      {actions}
    </div>}
    {children}
  </section>;
}

export function PageHeading({ eyebrow, title, description, children }: { eyebrow: string; title: string; description?: ReactNode; children?: ReactNode }) {
  return <div className="page-heading">
    <div><span className="eyebrow">{eyebrow}</span><h1>{title}</h1>{description && <p>{description}</p>}</div>
    {children}
  </div>;
}
