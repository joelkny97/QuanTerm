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
