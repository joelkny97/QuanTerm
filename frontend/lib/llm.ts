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
export interface AnalysisStep { node: 'route' | 'gather' | 'gap_fill' | 'plan' | 'merge' | 'note' | 'write' | 'consult' | 'tool' | 'calculate' | 'analyze' | 'synthesize' | 'verify' | 'revise' | 'rewrite' | 'finalize'; detail: string; ms: number; specialist?: string }
export type Intent = 'lookup' | 'compare' | 'news' | 'calculate' | 'financials' | 'price_move' | 'research' | 'refuse' | 'clarify';
export interface AnalysisTask {
  id: string; status: 'running' | 'succeeded' | 'failed'; question: string; intent: Intent | null; mode: string | null; symbol: string | null; symbols: string[];
  window?: { start: string; end: string; label: string }; refs: { kind: SavedRef['kind']; id: string; title: string }[]; trace: AnalysisStep[];
  plan: { title: string; facts: string[] }[]; notes: { step: string; text: string }[]; answer: string | null; issues: string[]; facts: Record<string, unknown>;
  sources: { n: number; kind: string | null; title: string | null; source: string | null; url: string | null; published_at: string | null }[];
  errors: Record<string, string>; guard: { input?: string; output?: 'clean' | 'redacted' | 'computed' | 'from_data'; revisions?: number }; error: string | null;
  tool_calls?: { n: number; tool: string; args: unknown; ok: boolean; error?: string }[];
  ledger?: Fact[]; cited?: string[]; specialists?: string[]; turn_id?: string; trace_url?: string;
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

/** "AAPL pe ttm 34.2 (2026-10-24) · from get_valuation" — what a citation chip says about its fact. */
export function describeFact(fact: Fact): string {
  return `${fact.label}: ${fact.value}${fact.period ? ` (${fact.period})` : ''} · from ${fact.source?.tool ?? fact.specialist}`;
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
