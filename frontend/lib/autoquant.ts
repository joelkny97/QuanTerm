/** AutoQuant payloads (see services/autoquant/api.py and quanterm/autoquant/run.py). */

export type StageStatus = 'pending' | 'running' | 'passed' | 'failed' | 'skipped' | 'error' | 'cancelled';
export type RunVerdict = 'running' | 'passed' | 'rejected' | 'failed' | 'error' | 'cancelled';
export type CandidateStatus = 'shadow' | 'paper' | 'candidate' | 'live_eligible' | 'retired';

export interface AutoQuantCatalog {
  stages: { name: string; gate: boolean }[];
  config: Record<string, unknown> & { feature_universes: string[]; model: string; history_days: number; mode: string };
  backend: string;
  features: { name: string; universe: string; label: string }[];
  mode_cap: 'shadow' | 'paper';
  runs_today: number;
  daily_cap: number;
}

export interface StageState { name: string; gate: boolean; status: StageStatus; summary: string; started_at: string | null; ended_at: string | null }

export interface RunRecord {
  request: string; universe: string[]; as_of: string; config: Record<string, unknown>; stages: StageState[];
  status: RunVerdict; summary: string; started_at: string; ended_at: string | null; run_id: string;
  agents: { agent: string; used_model?: boolean; model?: string | null; note?: string; references?: string[] }[];
  knowledge?: RunKnowledge;
  budget: Record<string, number>;
  candidate: { id: string | null; mode: string; feature: string; direction: string; weights: Record<string, number>; oos_sharpe: number; deflated_sharpe: number } | null;
}

/** A background job wrapping one run (services/api/jobs.py); `result` is present on the detail route once finished. */
export interface AutoQuantJob {
  id: string; status: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'; symbol: string; strategy: string;
  stage?: string | null; progress?: number; created_at: string; error: string | null; result?: RunRecord | null;
}

export interface Candidate {
  id: string; run_id: string; request: string; status: CandidateStatus; created_at: string; feature: string; direction: string;
  weights: Record<string, number>; params: Record<string, number>; explanation?: string; signals?: string[];
  metrics: { oos_sharpe: number; is_sharpe: number; oos_trades: number; cost_2x_oos_sharpe: number; deflated_sharpe: number; trials: number };
  approvals: { from: string | null; to: string; by: string; at: string; note: string }[];
}

/** The instruction mapping a request matched (quanterm/autoquant/knowledge.py → map_request). */
export interface StyleMapping { id: string; families: string[]; presets: string[]; direction: 'contrarian' | 'trend' | null; objective: string | null; text: string; hits: number }

/** What a run recorded about its knowledge: matched style, families it suggested but the run did not enable, retrieval mode. */
export interface RunKnowledge { mapping: string | null; suggested_families: string[]; missing_families: string[]; mode: 'vector' | 'keyword'; reason: string; documents: number; fingerprint: string }

export interface KnowledgeStatus { documents: number; rules: number; mappings: number; indexed: number | null; mode: 'vector' | 'keyword'; reason: string; fingerprint: string }
export interface KnowledgeRule { id: string; stages: string[]; title: string; text: string; probe: string }
export interface KnowledgeMapping { id: string; keywords: string[]; families: string[]; presets: string[]; direction: string | null; objective: string | null; text: string; examples: string[] }
export interface KnowledgeListing { status: KnowledgeStatus; rules: KnowledgeRule[]; mappings: KnowledgeMapping[] }

/** "rule:fresh_data" → "fresh data" (a retrieved reference, for display). */
export const referenceLabel = (source: string) => source.replace(/^(rule|mapping):/, '').replace(/_/g, ' ');

/** A saved request re-run on a schedule (quanterm/autoquant/schedules.py). */
export interface Sweep {
  id: string; name: string; every_hours: number; enabled: boolean; created_at: string; runs: number;
  last_run_at: string | null; last_job_id: string | null; last_error: string | null;
  request: { request: string; universe?: string[]; config?: Record<string, unknown> };
}

/** The request body that re-runs a finished run as it was configured. */
export const rerunBody = (run: Pick<RunRecord, 'request' | 'universe' | 'config'>) => ({ request: run.request, universe: run.universe, config: run.config });

export const LADDER: CandidateStatus[] = ['shadow', 'paper', 'candidate', 'live_eligible'];

/** The one step a candidate may take next (null at the top of the ladder or once retired). */
export function nextStep(status: CandidateStatus): CandidateStatus | null {
  const index = LADDER.indexOf(status);
  return index < 0 || index === LADDER.length - 1 ? null : LADDER[index + 1];
}

/** "autoquant:mean reversion in megacap tech" → the request text. */
export const requestOf = (job: Pick<AutoQuantJob, 'strategy'>) => job.strategy.replace(/^autoquant:/, '');

/** "AAPL, msft nvda" → ['AAPL', 'MSFT', 'NVDA'] (deduplicated, order kept). */
export function parseUniverse(text: string): string[] {
  return [...new Set(text.toUpperCase().split(/[\s,;]+/).map(item => item.trim()).filter(Boolean))];
}

export const isActive = (job: Pick<AutoQuantJob, 'status'>) => job.status === 'queued' || job.status === 'running';

/** The verdict to show for a job: the run's own status once it has finished, otherwise the job's. */
export const verdictOf = (job: AutoQuantJob): string => job.result?.status ?? job.status;
