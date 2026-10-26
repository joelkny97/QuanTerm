"use client";

import { useEffect, useState, type ReactNode } from 'react';
import { api } from '../lib/api';
import { answerBlocks, describeFact, factLink, isComputed, linkFigures, shortRef, stepStates, type AnalysisTask, type Fact, type SavedRef } from '../lib/llm';

const NODE_LABELS: Record<string, string> = {
  route: 'Understand the question', gather: 'Gather data', gap_fill: 'Fill a gap', merge: 'Number the evidence', note: 'Step note', draft: 'Draft an interpretation', compare: 'Compare the drafts', write: 'Write the answer', plan: 'Plan', consult: 'Check for missing data', tool: 'Tool call', calculate: 'Calculate', synthesize: 'Write the answer',
  verify: 'Check the figures', revise: 'Send back for a fix', rewrite: 'Rewrite the answer', finalize: 'Final checks',
};
const INTENT_LABELS: Record<string, string> = {
  waiting: 'Waiting for you',
  lookup: 'Quick answer', compare: 'Comparison', news: 'News', calculate: 'Calculation', financials: 'Financial analysis',
  price_move: 'Price move', research: 'Saved research review', refuse: 'Out of scope', clarify: 'Needs a ticker',
};

const KIND_LABELS: Record<SavedRef['kind'], string> = { run: 'Backtest', session: 'Session', result: 'Result', model: 'Model', forecast: 'Forecast' };
const MAX_REFS = 3;

export interface AttachedRef { kind: SavedRef['kind'] | null; id: string; title?: string }

/** Saved runs, sessions, models, forecasts and results to attach to a question by id. */
export function RefPicker({ refs, onChange, disabled }: { refs: AttachedRef[]; onChange: (refs: AttachedRef[]) => void; disabled?: boolean }) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [options, setOptions] = useState<SavedRef[]>([]);
  useEffect(() => {
    if (!open) return;
    const timer = setTimeout(() => {
      api<{ references: SavedRef[] }>(`v1/llm/references?q=${encodeURIComponent(query.trim())}`).then(found => setOptions(found.references)).catch(() => setOptions([]));
    }, 250);
    return () => clearTimeout(timer);
  }, [query, open]);
  return <div className="analysis-refs">
    <div className="analysis-refs-head">
      {refs.length > 0 ? <ul className="chips" aria-label="Attached saved work">{refs.map(ref => <li key={ref.id} className="symbol-token active">
        <span className="token-pick" title={ref.id}>{ref.kind && <em className="ref-kind">{KIND_LABELS[ref.kind]}</em>}{ref.title ? `${ref.title} · ` : ''}{shortRef({ kind: ref.kind ?? 'result', id: ref.id })}</span>
        <button type="button" className="token-remove" aria-label={`Remove ${ref.id}`} disabled={disabled} onClick={() => onChange(refs.filter(item => item.id !== ref.id))}>×</button>
      </li>)}</ul> : <span className="fineprint">Attach a backtest, research session, model or forecast to ask about it, or paste its id (run:…).</span>}
      <span className="analysis-refs-actions">{refs.length > 0 && <small className="ref-count">{refs.length}/{MAX_REFS} attached</small>}
        <button type="button" className="text-button" disabled={disabled || (!open && refs.length >= MAX_REFS)} onClick={() => setOpen(!open)}>{open ? 'Done' : '+ Saved work'}</button></span>
    </div>
    {open && <div className="analysis-picker">
      <input type="search" aria-label="Search saved work" placeholder="Search by ticker, name or id…" value={query} onChange={event => setQuery(event.target.value)} />
      <ul aria-label="Saved work">{options.slice(0, 12).map(option => {
        const attached = refs.some(ref => ref.id === option.id);
        return <li key={option.ref}>
          <button type="button" className={attached ? 'attached' : ''} aria-pressed={attached} disabled={disabled || (!attached && refs.length >= MAX_REFS)}
            onClick={() => onChange(attached ? refs.filter(ref => ref.id !== option.id) : [...refs, { kind: option.kind, id: option.id, title: option.title }])}>
            <em className={`ref-kind ${option.kind}`}>{KIND_LABELS[option.kind]}</em>
            <span className="ref-body"><strong>{option.title}</strong><span>{option.detail}{option.detail ? ' · ' : ''}{new Date(option.created_at).toLocaleDateString()} · {shortRef(option)}</span></span>
            <span className="ref-state">{attached ? '✓ Attached' : refs.length >= MAX_REFS ? '' : 'Attach'}</span>
          </button></li>;
      })}
        {!options.length && <li className="fineprint">Nothing saved matches.</li>}
      </ul>
    </div>}
  </div>;
}

/** An answer with its structure (headings, bullets, tables) and every cited figure as a link to its data. */
export function CitedText({ text, facts }: { text: string; facts?: Fact[] }) {
  const blocks = answerBlocks(text);
  return <div className="assistant-answer">{blocks.map((block, index) => block.kind === 'heading' ? <h4 key={index}><Inline text={block.text} facts={facts} /></h4>
    : block.kind === 'list' ? <ul key={index}>{block.items.map((item, at) => <li key={at}><Inline text={item} facts={facts} /></li>)}</ul>
    : block.kind === 'table' ? <div key={index} className="table-scroll"><table className="answer-table"><thead><tr>{block.header.map((cell, at) => <th key={at}>{cell}</th>)}</tr></thead>
        <tbody>{block.rows.map((row, at) => <tr key={at}>{row.map((cell, column) => <td key={column}><Inline text={cell} facts={facts} /></td>)}</tr>)}</tbody></table></div>
    : <p key={index} className="assistant-text"><Inline text={block.text} facts={facts} /></p>)}</div>;
}

/** Bold (**…**) and cited figures inside a line of an answer. */
function Inline({ text, facts }: { text: string; facts?: Fact[] }) {
  return <>{text.split(/(\*\*[^*]+\*\*)/).map((part, index) => /^\*\*[^*]+\*\*$/.test(part)
    ? <strong key={index}><Figures text={part.slice(2, -2)} facts={facts} /></strong> : <Figures key={index} text={part} facts={facts} />)}</>;
}

function Figures({ text, facts }: { text: string; facts?: Fact[] }) {
  const byId = new Map((facts ?? []).map(fact => [fact.id, fact]));
  return <>{linkFigures(text).map((segment, index) => {
    if ('text' in segment) return <span key={index}>{segment.text}</span>;
    const cited = ('figure' in segment ? segment.ids : segment.source).map(id => byId.get(id)).filter((fact): fact is Fact => !!fact);
    if (!cited.length) return <span key={index}>{'figure' in segment ? segment.figure : ''}</span>;
    const [fact] = cited;
    const href = factLink(fact);
    const label = 'figure' in segment ? segment.figure : '↗';
    const describe = cited.map(describeFact).join('; ');
    const pop = <span role="tooltip" className="figure-pop">{cited.map(item => <span key={item.id}>
      <strong>{item.label}</strong><b>{String(item.value)}{item.period ? ` · ${item.period}` : ''}</b>
      <small>{isComputed(item) ? 'Computed by QuanTerm' : `From ${item.source?.tool ?? item.specialist}`}{factLink(item) ? ' · opens the data' : ''}</small></span>)}</span>;
    const className = `figure-link${isComputed(fact) ? ' computed' : ''}${'source' in segment ? ' source' : ''}`;
    return <span key={index} className="figure">{href
      ? <a className={className} href={href} target="_blank" rel="noreferrer" aria-label={`${label}: ${describe}`}>{label}</a>
      : <button type="button" className={className} aria-label={`${label}: ${describe}`}>{label}</button>}{pop}</span>;
  })}</>;
}

/** One assistant reply: the answer with its citations, its checks and sources, how it was reached, and (``children``) what can be done with it. */
export function AnalysisTurn({ task, children }: { task: Omit<AnalysisTask, 'status'> & { status: AnalysisTask['status'] | 'waiting' }; children?: ReactNode }) {
  const running = task.status === 'running';
  const states = stepStates({ plan: task.plan, notes: task.notes, status: task.status === 'waiting' ? 'running' : task.status });
  const verify = [...task.trace].reverse().find(step => step.node === 'verify');
  const output = task.guard?.output;
  const label = task.status === 'waiting' ? INTENT_LABELS.waiting : INTENT_LABELS[task.intent ?? ''] ?? 'Working';
  const check = task.intent === 'refuse' ? 'Refused by the input guard; no model was called.'
    : task.intent === 'clarify' ? 'Asked for a ticker; no model was called.'
    : task.intent === 'calculate' ? 'Computed by the calculator, not generated by the model.'
    : output === 'from_data' ? 'Answered straight from the data by a template; no model was used.'
    : output === 'clean' ? 'Every figure in the answer matches the gathered data.'
    : output === 'redacted' ? `Some figures could not be verified and were removed. ${verify?.detail ?? ''}`
    : '';
  return <div className={`assistant-turn assistant ${task.intent === 'refuse' ? 'refused' : ''}`}>
    <span className="section-label">Assistant{task.variant ? <span className="variant-tag" title="A/B mode: the implementation that answered (only administrators see this)">{task.variant}</span> : null} · {label}{task.symbols?.length ? ` · ${task.symbols.join(', ')}` : ''}{task.refs.length ? ` · ${task.refs.map(ref => ref.title).join(', ')}` : ''}</span>
    {task.answer && task.status !== 'waiting' ? <CitedText text={task.answer} facts={task.ledger} />
      : task.status === 'waiting' ? null
      : <p className="assistant-text" role="status">{running ? `${NODE_LABELS[task.trace.at(-1)?.node ?? 'route'] ?? 'Working'}${task.trace.at(-1)?.specialist ? ` · ${task.trace.at(-1)?.specialist}` : ''}…` : task.error ?? 'No answer.'}</p>}
    {check && !running && <p className={`fineprint ${output === 'redacted' || task.intent === 'refuse' ? 'bad' : 'ok'}`} role="status">{check}</p>}
    {task.sources?.length > 0 && <div className="news-tags wrap assistant-sources">{task.sources.map(source => source.url
      ? <a key={source.n} className="chip" href={source.url} target="_blank" rel="noreferrer">[{source.n}] {source.source || 'source'}: {(source.title || '').slice(0, 48)}</a>
      : <span key={source.n} className="chip">[{source.n}] {(source.title || '').slice(0, 48)}</span>)}</div>}
    {task.confidence && !running && <p className={`fineprint answer-confidence ${task.confidence.level}`} role="status">
      Confidence {task.confidence.level}: {task.confidence.drafts} draft{task.confidence.drafts === 1 ? '' : 's'} compared, {Math.round(task.confidence.agreement * 100)}% overlap in the facts they rely on
      {task.confidence.shared_facts.length ? `, ${task.confidence.shared_facts.length} used by all` : ''}{(task.calculations ?? []).filter(item => item.ok && !item.reused).length
        ? `; ${(task.calculations ?? []).filter(item => item.ok && !item.reused).length} figure(s) calculated by QuanTerm` : ''}.</p>}
    {children}
    {task.trace.length > 0 && task.intent !== 'refuse' && <details className="analysis-how" open={running && task.plan.length > 0}>
      <summary>How this was answered{task.specialists?.length ? ` · ${task.specialists.length} specialist${task.specialists.length === 1 ? '' : 's'}` : ''}{task.plan.length ? ` · ${task.plan.length} steps` : ''}{task.ledger?.length ? ` · ${task.ledger.length} facts` : ''}{task.tool_calls?.length ? ` · ${task.tool_calls.length} tool call${task.tool_calls.length === 1 ? '' : 's'}` : ''}</summary>
      <ol className="analysis-steps" aria-label="Analysis steps">
        {task.trace.filter(step => ['route', 'plan', 'gather', 'gap_fill', 'merge', 'calculate', 'consult', 'tool'].includes(step.node)).map((step, index) => <li key={`a${index}`} className="done"><span>{NODE_LABELS[step.node]}{step.specialist ? ` · ${step.specialist}` : ''}</span><small>{step.detail}</small></li>)}
        {task.plan.map((step, index) => <li key={step.title} className={states[index]}>
          <details open={states[index] === 'running'}>
            <summary><span>{step.title}</span><small>{states[index] === 'running' ? 'thinking…' : states[index] === 'waiting' ? 'waiting' : (step.facts.some(key => key in (task.facts || {})) ? `uses ${step.facts.filter(key => key in (task.facts || {})).join(', ')}` : `${step.facts.join(', ')} specialist`)}</small></summary>
            {task.notes[index] && <p className="assistant-text">{task.notes[index].text}</p>}
          </details>
        </li>)}
        {task.trace.filter(step => ['draft', 'compare', 'synthesize', 'write', 'verify', 'revise', 'rewrite', 'finalize'].includes(step.node)).map((step, index) => <li key={`b${index}`} className="done"><span>{NODE_LABELS[step.node]}</span><small>{step.detail}</small></li>)}
      </ol>
      {Object.keys(task.errors || {}).length > 0 && <p className="fineprint">Unavailable: {Object.entries(task.errors).map(([key, value]) => `${key} (${value})`).join('; ')}</p>}
      {!!task.drafts?.length && <details className="analysis-drafts"><summary>Drafts compared ({task.drafts.length})</summary>
        {task.drafts.map((draft, index) => <div key={index} className="analysis-draft">
          <span className="section-label">Draft {index + 1} · {draft.figures - draft.wrong} of {draft.figures} figures matched</span>
          <CitedText text={draft.text} facts={task.ledger} />
        </div>)}
        {!!task.calculations?.length && <ul className="analysis-calcs" aria-label="Calculated by QuanTerm">{task.calculations.map((item, index) =>
          <li key={index}><code>{item.expression}</code> {item.ok ? `= ${item.value}` : `not calculated: ${item.error}`}</li>)}</ul>}
      </details>}
      {Object.keys(task.facts || {}).length > 0 && <details className="analysis-facts"><summary>Data used ({Object.keys(task.facts).join(', ')})</summary><pre>{JSON.stringify(task.facts, null, 1)}</pre></details>}
    </details>}
  </div>;
}
