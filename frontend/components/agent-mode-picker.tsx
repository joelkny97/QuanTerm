"use client";

import { useEffect, useRef, useState, type KeyboardEvent } from 'react';
import { Icon } from './shell/icons';

export type AgentMode = 'assistant' | 'workflow';

export const AGENT_MODES: readonly { id: AgentMode; title: string; kind: string; icon: string; description: string }[] = [
  { id: 'assistant', title: 'Assistant', kind: 'Single agent', icon: 'assistant', description: 'Ask about tickers, companies or saved work. Specialist analysts answer, and every figure is cited and checked.' },
  { id: 'workflow', title: 'AutoQuant', kind: 'Workflow', icon: 'workflow', description: 'Automated research runs: data, QC, statistical, feature and backtest gates, then solver-tuned signal candidates.' },
];

/** A model-picker style dropdown that switches the assistant between the single-agent chat and the AutoQuant workflow. */
export function AgentModePicker({ mode, onChange, disabled }: { mode: AgentMode; onChange: (mode: AgentMode) => void; disabled?: boolean }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const options = useRef<(HTMLButtonElement | null)[]>([]);
  const current = AGENT_MODES.find(item => item.id === mode) ?? AGENT_MODES[0];

  useEffect(() => {
    if (!open) return;
    options.current[AGENT_MODES.findIndex(item => item.id === mode)]?.focus();
    const close = (event: MouseEvent) => { if (!box.current?.contains(event.target as Node)) setOpen(false); };
    document.addEventListener('mousedown', close);
    return () => document.removeEventListener('mousedown', close);
  }, [open, mode]);

  function choose(next: AgentMode) { setOpen(false); if (next !== mode) onChange(next); }

  function keys(event: KeyboardEvent) {
    if (event.key === 'Escape') { setOpen(false); return; }
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
    event.preventDefault();
    const at = options.current.findIndex(item => item === document.activeElement);
    const step = event.key === 'ArrowDown' ? 1 : -1;
    options.current[(at + step + AGENT_MODES.length) % AGENT_MODES.length]?.focus();
  }

  return <div className="agent-mode" ref={box} onKeyDown={keys}>
    <button type="button" className="agent-mode-button" aria-haspopup="listbox" aria-expanded={open} aria-label={`Agent mode: ${current.title} (${current.kind})`}
      disabled={disabled} onClick={() => setOpen(!open)}>
      <Icon name={current.icon} />
      <span><strong>{current.title}</strong><small>{current.kind}</small></span>
      <Icon name="chevron" />
    </button>
    {open && <div className="agent-mode-menu" role="listbox" aria-label="Agent mode">
      <span className="section-label">Agent mode</span>
      {AGENT_MODES.map((item, index) => <button key={item.id} ref={element => { options.current[index] = element; }} type="button" role="option" aria-selected={item.id === mode}
        className="agent-mode-option" onClick={() => choose(item.id)}>
        <Icon name={item.icon} />
        <span><strong>{item.title} <em>{item.kind}</em></strong><small>{item.description}</small></span>
        {item.id === mode && <Icon name="check" />}
      </button>)}
    </div>}
  </div>;
}
