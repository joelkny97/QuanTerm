/** Assistant payloads (see services/api/llm.py). */

export interface LlmStatus {
  provider: string;
  embed_provider: string;
  base_url: string;
  chat_model: string;
  embed_model: string;
  embed_dim: number;
  authenticated: boolean;
  reachable: boolean;
  models: string[];
  chat_ready: boolean;
  embed_ready: boolean;
  vectors: number;
  error?: string;
}

/** A saved item the analysis can refer to by id (services/api/llm.py → /v1/llm/references). */
export interface SavedRef { ref: string; kind: 'run' | 'session' | 'result' | 'model' | 'forecast'; id: string; title: string; symbol: string | null; created_at: string; detail: string }
export interface AnalysisStep { node: 'route' | 'gather' | 'gap_fill' | 'plan' | 'merge' | 'note' | 'draft' | 'compare' | 'write' | 'consult' | 'tool' | 'calculate' | 'analyze' | 'synthesize' | 'verify' | 'revise' | 'rewrite' | 'finalize'; detail: string; ms: number; specialist?: string }
export type Intent = 'lookup' | 'compare' | 'news' | 'calculate' | 'financials' | 'price_move' | 'research' | 'refuse' | 'clarify';
export interface AnalysisTask {
  id: string; status: 'running' | 'succeeded' | 'failed'; question: string; intent: Intent | null; mode: string | null; symbol: string | null; symbols: string[];
  window?: { start: string; end: string; label: string }; refs: { kind: SavedRef['kind']; id: string; title: string }[]; trace: AnalysisStep[];
  plan: { title: string; facts: string[] }[]; notes: { step: string; text: string }[]; answer: string | null; issues: string[]; facts: Record<string, unknown>;
  sources: { n: number; kind: string | null; title: string | null; source: string | null; url: string | null; published_at: string | null }[];
  errors: Record<string, string>; guard: { input?: string; output?: 'clean' | 'redacted' | 'computed' | 'from_data'; revisions?: number }; error: string | null;
  tool_calls?: { n: number; tool: string; args: unknown; ok: boolean; error?: string }[];
  ledger?: Fact[]; cited?: string[]; specialists?: string[]; turn_id?: string; trace_url?: string;
  variant?: string;  // administrators only, in A/B mode: which implementation answered
  drafts?: { text: string; score: number; figures: number; wrong: number; cited: string[] }[];
  calculations?: { expression: string; ok: boolean; value?: number; id?: string; error?: string; reused?: boolean }[];
  confidence?: { level: 'high' | 'medium' | 'low'; agreement: number; draft_accuracy: number; drafts: number; shared_facts: string[] } | null;
}

/** A numbered fact the answer cites as [F12] (quanterm/llm/agent/ledger.py). */
export interface Fact { id: string; key: string; label: string; value: string | number; unit: string; period: string | null; specialist: string; source: { tool: string; args: Record<string, unknown> } }

/** What a paused turn is asking for (an interrupt), e.g. which ticker a question is about. */
export interface Ask { id?: string | null; kind: string; message: string; question?: string; suggestions?: string[] }

/** A conversation and its turns (services/api/llm.py → /v1/llm/threads). */
export interface Thread { id: string; title: string; created_at: string; updated_at: string; turns?: number }
export type TurnStatus = 'running' | 'waiting' | 'succeeded' | 'failed';
export interface ThreadTurn extends Omit<AnalysisTask, 'status' | 'id'> { id: string; status: TurnStatus; interrupt?: Ask | null; created_at?: string; feedback?: number }
export interface ThreadDetail extends Omit<Thread, 'turns'> { turns: ThreadTurn[]; busy: boolean; pending: Ask | null }

export interface StreamEvent { event: string; data: unknown }

/** Server-Sent Events from a text buffer: complete events, and the incomplete remainder to keep for the next chunk. */
export function parseSse(buffer: string): { events: StreamEvent[]; rest: string } {
  const blocks = buffer.replace(/\r\n/g, '\n').split('\n\n');
  const rest = blocks.pop() ?? '';
  const events: StreamEvent[] = [];
  for (const block of blocks) {
    let event = 'message';
    const data: string[] = [];
    for (const line of block.split('\n')) {
      if (!line || line.startsWith(':')) continue;          // comments are heartbeats
      const colon = line.indexOf(':');
      const field = colon < 0 ? line : line.slice(0, colon);
      const value = colon < 0 ? '' : line.slice(colon + 1).replace(/^ /, '');
      if (field === 'event') event = value;
      else if (field === 'data') data.push(value);
    }
    if (!data.length) continue;
    try { events.push({ event, data: JSON.parse(data.join('\n')) }); }
    catch { events.push({ event, data: data.join('\n') }); }
  }
  return { events, rest };
}

export type Segment = { text: string } | { cite: string[]; raw: string };
const CITATION = /\[\s*F\d+(?:\s*[,;]\s*F?\d+)*\s*\]/g;

/** An answer split into text and [F#] citations ("[F3, F9]" cites two facts). */
export function splitCitations(text: string): Segment[] {
  const out: Segment[] = [];
  let last = 0;
  for (const match of text.matchAll(CITATION)) {
    if (match.index! > last) out.push({ text: text.slice(last, match.index) });
    out.push({ cite: [...match[0].matchAll(/F?(\d+)/g)].map(found => `F${found[1]}`), raw: match[0] });
    last = match.index! + match[0].length;
  }
  if (last < text.length) out.push({ text: text.slice(last) });
  return out;
}

export type FigureSegment = { text: string } | { figure: string; ids: string[] } | { source: string[] };
const FIGURE = /[-+−]?\$?\d[\d,]*(?:\.\d+)?(?:\s?(?:%|[KMBT]\b|bps\b|x\b)|\s(?:thousand|million|billion|trillion|bn|mn)\b)?/gi;

/** An answer with each cited figure as one piece: "rose 5.2% [F3]" → text "rose ", figure "5.2%" (cites F3). A figure
 *  belongs to the citation after it within the same sentence (the verifier reads it the same way); a citation with no
 *  figure before it stays a bare source link. */
export function linkFigures(text: string): FigureSegment[] {
  const out: FigureSegment[] = [];
  let pending = '';
  for (const segment of splitCitations(text)) {
    if ('text' in segment) { pending += segment.text; continue; }
    const figures = [...pending.matchAll(FIGURE)].filter(match => !/^\d{4}$/.test(match[0].trim()) || pending.length === 0);
    const last = figures.at(-1);
    const between = last ? pending.slice(last.index! + last[0].length) : '';
    if (last && between.length <= 40 && !/[.!?](\s|$)|\n/.test(between) && !/\[\d+\]/.test(between)) {
      if (last.index) out.push({ text: pending.slice(0, last.index) });
      out.push({ figure: last[0].trim(), ids: segment.cite });
      pending = between.replace(/\s+$/, '');
    } else {
      if (pending) out.push({ text: pending.replace(/\s+$/, '') });
      out.push({ source: segment.cite });
      pending = '';
    }
  }
  if (pending) out.push({ text: pending });
  return out.filter(segment => !('text' in segment) || segment.text !== '');
}

const COMPUTED_TOOLS = ['derive_fundamentals', 'derive_run', 'price_moves', 'calculate', 'compare_stocks'];

/** Whether QuanTerm computed the figure (growth, margins, excess return, market-adjusted moves, rankings) rather than reading it. */
export const isComputed = (fact: Fact) => COMPUTED_TOOLS.includes(fact.source?.tool) || fact.key.startsWith('derived_') || fact.key.startsWith('tool.calculate');

/** Where a fact's data lives in QuanTerm, for the figure's link (null when there is no page, e.g. a calculation). */
export function factLink(fact: Fact): string | null {
  const [name, subject] = fact.key.split('.');
  const argument = fact.source?.args?.symbol;
  const symbol = typeof argument === 'string' ? argument : /^[\^A-Z][A-Z0-9.\-=^]{0,19}$/.test(subject ?? '') ? subject : '';
  const query = symbol ? `?symbol=${encodeURIComponent(symbol)}` : '';
  const saved = /^(?:derived_)?(run|session|model|result|forecast):/.exec(name);
  if (saved) return saved[1] === 'run' ? '/library/objects?type=reports' : saved[1] === 'forecast' ? '/forecast' : '/research';
  if (name === 'tool' || name.startsWith('tool') && fact.key.startsWith('tool.calculate')) return null;
  const tool = fact.source?.tool ?? '';
  if (['prices', 'moves'].includes(name) || ['get_price_history', 'price_moves'].includes(tool)) return `/data/historical${query}`;
  if (['news', 'headlines', 'news_summary', 'retrieved'].includes(name) || tool === 'get_news') return `/data/news${query}`;
  if (name === 'events' || tool === 'get_events') return `/data/events${query}`;
  if (name === 'options' || tool === 'get_options_metrics') return `/data/options${query}`;
  if (name === 'entity' || tool === 'lookup_entity') return symbol ? `/universe?q=${encodeURIComponent(symbol)}` : '/universe';
  if (['valuation', 'comparison', 'quarterly', 'annual', 'derived_quarterly', 'derived_annual'].includes(name) || ['get_valuation', 'get_fundamentals', 'compare_stocks', 'derive_fundamentals'].includes(tool))
    return `/data/fundamentals${query}`;
  return null;
}

/** "AAPL pe ttm 34.2 (2026-10-24) · from get_valuation" — what a citation chip says about its fact. */
export function describeFact(fact: Fact): string {
  return `${fact.label}: ${fact.value}${fact.period ? ` (${fact.period})` : ''} · ${isComputed(fact) ? 'computed by QuanTerm' : `from ${fact.source?.tool ?? fact.specialist}`}`;
}

/** "run:cdf59ef4…" — short label for a reference chip. */
export const shortRef = (ref: Pick<SavedRef, 'kind' | 'id'>) => `${ref.kind}:${ref.id.slice(0, 8)}`;

/** Parses "run:<32 hex>" (or a bare id) from a link or pasted text. */
export function parseRef(text: string): { kind: SavedRef['kind'] | null; id: string } | null {
  const found = /(?:^|[^a-z0-9])(?:(run|session|result|model|forecast)[:#])?([a-f0-9]{32})(?![a-z0-9])/i.exec(text.trim());
  return found ? { kind: (found[1]?.toLowerCase() as SavedRef['kind']) ?? null, id: found[2].toLowerCase() } : null;
}

/** Which plan steps are done, running or waiting, from the trace so far. */
export function stepStates(task: Pick<AnalysisTask, 'plan' | 'notes' | 'status'>): ('done' | 'running' | 'waiting')[] {
  const done = task.notes.length;
  // Small models write no per-step notes: the steps are covered by the answer, so they finish with it.
  return task.plan.map((_, index) => index < done || task.status === 'succeeded' ? 'done' : index === done && task.status === 'running' ? 'running' : 'waiting');
}


export type Block = { kind: 'heading'; text: string } | { kind: 'list'; items: string[] } | { kind: 'table'; header: string[]; rows: string[][] } | { kind: 'paragraph'; text: string };

const cells = (line: string) => line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(cell => cell.trim());

/** An answer's structure: headings (#…), bullet lists (- * •), pipe tables and paragraphs. Inline text stays as written. */
export function answerBlocks(text: string): Block[] {
  const blocks: Block[] = [];
  const lines = text.replace(/\r\n/g, '\n').split('\n');
  let paragraph: string[] = [];
  const flush = () => { if (paragraph.length) blocks.push({ kind: 'paragraph', text: paragraph.join('\n').trim() }); paragraph = []; };
  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index];
    if (!line.trim()) { flush(); continue; }
    const heading = /^\s{0,3}#{1,4}\s+(.+?)\s*#*\s*$/.exec(line);
    if (heading) { flush(); blocks.push({ kind: 'heading', text: heading[1].replace(/^\*\*(.*)\*\*$/, '$1') }); continue; }
    if (/^\s*\|.*\|\s*$/.test(line) && index + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[index + 1])) {
      flush();
      const header = cells(line);
      const rows: string[][] = [];
      index += 2;
      while (index < lines.length && /^\s*\|.*\|\s*$/.test(lines[index])) { rows.push(cells(lines[index])); index += 1; }
      index -= 1;
      blocks.push({ kind: 'table', header, rows });
      continue;
    }
    const bullet = /^\s*(?:[-*•]|\d+[.)])\s+(.+)$/.exec(line);
    if (bullet) {
      flush();
      const last = blocks.at(-1);
      if (last?.kind === 'list') last.items.push(bullet[1]); else blocks.push({ kind: 'list', items: [bullet[1]] });
      continue;
    }
    paragraph.push(line);
  }
  flush();
  return blocks;
}
