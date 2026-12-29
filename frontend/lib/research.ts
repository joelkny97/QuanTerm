/** Research lab types and pipeline helpers (mirrors quanterm/research/blocks.py). */

export interface ParamSpec { name: string; kind: 'int' | 'float' | 'series' | 'symbol' | 'field' | 'series_list' | 'choice'; default: unknown; min: number | null; max: number | null; optional: boolean; label: string; choices?: string[] }
export interface BlockSpec { op: string; label: string; category: 'transform' | 'cross' | 'company' | 'arithmetic' | 'condition' | 'logic'; output: 'series' | 'bool'; takes_input: boolean; overlay: boolean; description: string; params: ParamSpec[] }
export interface TestSpec { name: string; label: string; min_instruments: number; params: string[] }
export interface Catalog { blocks: BlockSpec[]; fields: string[]; tests: TestSpec[]; max_blocks: number }

export interface Block { id: string; op: string; input?: string; params: Record<string, unknown> }
/** short_entry opens a short (state: short while it holds); short_exit covers it in event mode. */
export interface Signal { entry: string; exit?: string; short_entry?: string; short_exit?: string; mode: 'state' | 'event' }
export interface Pipeline { blocks: Block[]; signal?: Signal; score?: string }
export interface Instrument { symbol: string; dataset_id?: string }

export interface Horizon { horizon: number; signals: number; hit_rate: number | null; mean_return: number | null; baseline_return: number | null }
export interface Diagnostics {
  bars: number; signals: number; exposure: number | null; turnover: number | null; total_return: number | null; benchmark_return: number | null;
  sharpe: number | null; max_drawdown: number | null; ic: number | null; rank_ic: number | null; horizons: Horizon[]; decay: (number | null)[];
  histogram?: { counts: number[]; edges: number[] }; curves: { equity: (number | null)[]; benchmark: (number | null)[]; drawdown: (number | null)[] };
}
export interface SeriesOut { id: string; label: string; values: (number | null)[] }
export interface SymbolResult {
  symbol: string; source: { dataset_id?: string; source?: string }; timestamps: string[]; close: (number | null)[];
  overlays: SeriesOut[]; panes: SeriesOut[]; conditions: { id: string; label: string; true_bars: number }[];
  position: (number | null)[]; entries: number[]; exits: number[]; diagnostics: Diagnostics | null;
}
export interface Correlation { symbols: string[]; matrix: (number | null)[][]; observations: number }
export interface EvaluateResult { kind: 'evaluate'; as_of: string; pipeline: Pipeline; results: SymbolResult[]; correlation: Correlation | null; assumptions: string[] }
export interface StatsResult { kind: 'stats'; test: string; [key: string]: unknown }

export interface SessionState { instruments: Instrument[]; start: string; end: string; pipeline: Pipeline; test?: string; params?: Record<string, unknown> }
export interface Session { id: string; name: string; mode: 'rules' | 'stats' | 'ml' | 'custom' | 'portfolio'; updated_at: string; state: SessionState }

const ID = /^[a-z][a-z0-9_]{0,31}$/;
export const isBlockId = (value: string) => ID.test(value);

/** Ids a block may reference: price fields plus every earlier block. */
export function referencesBefore(pipeline: Pipeline, index: number, catalog: Catalog, output?: 'series' | 'bool'): string[] {
  const earlier = pipeline.blocks.slice(0, index).filter(block => !output || catalog.blocks.find(spec => spec.op === block.op)?.output === output).map(block => block.id);
  return output === 'bool' ? earlier : [...catalog.fields, ...earlier];
}

export function outputOf(pipeline: Pipeline, id: string, catalog: Catalog): 'series' | 'bool' | null {
  if (catalog.fields.includes(id)) return 'series';
  const block = pipeline.blocks.find(item => item.id === id);
  return block ? catalog.blocks.find(spec => spec.op === block.op)?.output ?? null : null;
}

/** A fresh id like `sma_2` that is not taken yet. */
export function nextId(pipeline: Pipeline, op: string): string {
  const base = op.replace(/[^a-z0-9_]/g, '').slice(0, 24) || 'block';
  for (let n = 1; ; n++) {
    const candidate = n === 1 ? base : `${base}_${n}`;
    if (!pipeline.blocks.some(block => block.id === candidate) && !['open', 'high', 'low', 'close', 'volume'].includes(candidate)) return candidate;
  }
}

/** Rename a block and every reference to it. */
export function renameBlock(pipeline: Pipeline, from: string, to: string): Pipeline {
  const swap = (value: unknown) => value === from ? to : Array.isArray(value) ? value.map(item => item === from ? to : item) : value;
  return {
    blocks: pipeline.blocks.map(block => ({ ...block, id: block.id === from ? to : block.id, input: swap(block.input) as string | undefined, params: Object.fromEntries(Object.entries(block.params).map(([key, value]) => [key, swap(value)])) })),
    signal: pipeline.signal && { ...pipeline.signal, entry: swap(pipeline.signal.entry) as string, exit: swap(pipeline.signal.exit) as string | undefined,
      short_entry: swap(pipeline.signal.short_entry) as string | undefined, short_exit: swap(pipeline.signal.short_exit) as string | undefined },
    score: swap(pipeline.score) as string | undefined,
  };
}

/** Remove a block and any references that would dangle. */
export function removeBlock(pipeline: Pipeline, id: string): Pipeline {
  const blocks = pipeline.blocks.filter(block => block.id !== id);
  const drop = (value?: string) => value === id ? undefined : value;
  let signal = pipeline.signal && pipeline.signal.entry !== id
    ? { ...pipeline.signal, exit: drop(pipeline.signal.exit), short_entry: drop(pipeline.signal.short_entry), short_exit: drop(pipeline.signal.short_exit) } : undefined;
  // A short side needs both legs in event mode; without its entry the exit is meaningless.
  if (signal && (!signal.short_entry || (signal.mode === 'event' && !signal.short_exit))) signal = { ...signal, short_entry: undefined, short_exit: undefined };
  return { blocks, signal: signal?.mode === 'event' && !signal.exit ? { ...signal, mode: 'state', short_exit: undefined } : signal, score: pipeline.score === id ? undefined : pipeline.score };
}

export const TEMPLATES: { name: string; description: string; pipeline: (other?: string) => Pipeline }[] = [
  { name: 'Moving-average trend', description: 'Long while the 20-day SMA is above the 50-day SMA.', pipeline: () => ({
    blocks: [{ id: 'fast', op: 'sma', input: 'close', params: { window: 20 } }, { id: 'slow', op: 'sma', input: 'close', params: { window: 50 } }, { id: 'trend', op: 'gt', input: 'fast', params: { other: 'slow' } }],
    signal: { entry: 'trend', mode: 'state' }, score: 'fast' }) },
  { name: 'Z-score mean reversion', description: 'Buy when price is 1.5σ below its 20-day mean; exit at the mean.', pipeline: () => ({
    blocks: [{ id: 'z', op: 'zscore', input: 'close', params: { window: 20 } }, { id: 'cheap', op: 'lt', input: 'z', params: { value: -1.5 } }, { id: 'reverted', op: 'gt', input: 'z', params: { value: 0 } }],
    signal: { entry: 'cheap', exit: 'reverted', mode: 'event' }, score: 'z' }) },
  { name: 'RSI oversold', description: 'Enter when RSI(14) drops below 30, exit above 55.', pipeline: () => ({
    blocks: [{ id: 'rsi', op: 'rsi', input: 'close', params: { window: 14 } }, { id: 'oversold', op: 'lt', input: 'rsi', params: { value: 30 } }, { id: 'recovered', op: 'gt', input: 'rsi', params: { value: 55 } }],
    signal: { entry: 'oversold', exit: 'recovered', mode: 'event' }, score: 'rsi' }) },
  { name: 'Donchian breakout', description: 'Long on a close above the prior 20-day high, exit below the prior 10-day low.', pipeline: () => ({
    blocks: [{ id: 'high20', op: 'rolling_max', input: 'high', params: { window: 20 } }, { id: 'prior_high', op: 'lag', input: 'high20', params: { periods: 1 } },
      { id: 'low10', op: 'rolling_min', input: 'low', params: { window: 10 } }, { id: 'prior_low', op: 'lag', input: 'low10', params: { periods: 1 } },
      { id: 'breakout', op: 'gt', input: 'close', params: { other: 'prior_high' } }, { id: 'breakdown', op: 'lt', input: 'close', params: { other: 'prior_low' } }],
    signal: { entry: 'breakout', exit: 'breakdown', mode: 'event' } }) },
  { name: 'Pair spread z-score', description: 'Rolling OLS spread versus a second instrument; long the first leg when the spread is stretched low.', pipeline: other => ({
    blocks: [{ id: 'spread', op: 'spread', input: 'close', params: { symbol: other ?? 'SPY', field: 'close', window: 60 } }, { id: 'spread_z', op: 'zscore', input: 'spread', params: { window: 60 } },
      { id: 'stretched', op: 'lt', input: 'spread_z', params: { value: -2 } }, { id: 'normal', op: 'gt', input: 'spread_z', params: { value: 0 } }],
    signal: { entry: 'stretched', exit: 'normal', mode: 'event' }, score: 'spread_z' }) },
];

// Frontier optimizer (Research → Portfolio) ---------------------------------------------------

export interface FrontierHoldout { total_return: number; annual_return: number; volatility: number; sharpe: number | null; max_drawdown: number }
export interface FrontierPortfolio {
  label: string; expected_return: number | null; volatility: number | null; sharpe: number | null;
  weights: Record<string, number>; risk_share: Record<string, number>; holdout: FrontierHoldout | null;
}
export type FrontierPortfolioKey = 'min_variance' | 'max_sharpe' | 'equal_weight' | 'best_random' | 'current';
export interface FrontierPoint { expected_return: number | null; volatility: number | null; sharpe: number | null }
export interface FrontierResult {
  kind: 'frontier'; universe: string[];
  window: { estimation: [string, string]; sessions: number; holdout: [string, string] | null; holdout_sessions: number };
  settings: { returns: string; covariance: string; allow_short: boolean; min_weight: number; max_weight: number; risk_free: number; points: number; holdout_fraction: number; simulations: number; seed: number };
  estimates: { mean_shrinkage: number | null; covariance_shrinkage: number | null; correlation: number[][] };
  assets: (FrontierPoint & { symbol: string })[];
  random: { count: number; plotted: number; seed: number; volatility: number[]; expected_return: number[]; sharpe: (number | null)[]; sharpe_range: [number | null, number | null] };
  frontier: FrontierPoint[];
  portfolios: Partial<Record<FrontierPortfolioKey, FrontierPortfolio>> & Record<'min_variance' | 'max_sharpe' | 'equal_weight' | 'best_random', FrontierPortfolio>;
  capital_market_line: { risk_free: number; slope: number | null };
  provenance: { symbol: string; bars: number; first: string; last: string; source: string; dataset_id?: string | null; stale: boolean; refreshed: boolean; lag_sessions: number | null }[];
  notes: string[];
}
export interface FrontierCatalog { max_universe: number; returns: string[]; covariance: string[]; min_sessions: number; simulations: { default: number; min: number; max: number } }

/** Most instruments the research lab takes: the frontier optimizer allows more than the other modes. */
export const LAB_LIMIT = 8;
export const FRONTIER_LIMIT = 30;

/** Research-lab URL that opens the frontier optimizer on a universe, optionally with current weights to compare. */
export function frontierLink(universe: readonly string[], start?: string, end?: string, weights?: Record<string, number>): string {
  const params = new URLSearchParams({ mode: 'portfolio', symbols: universe.slice(0, FRONTIER_LIMIT).join(',') });
  if (start) params.set('start', start);
  if (end) params.set('end', end);
  const held = Object.entries(weights ?? {}).filter(([symbol, weight]) => universe.includes(symbol) && Number.isFinite(weight) && Math.abs(weight) > 1e-6);
  if (held.length) params.set('weights', held.map(([symbol, weight]) => `${symbol}:${Number(weight.toFixed(6))}`).join(','));
  return `/research?${params.toString()}`;
}

/** `AAPL:0.25,MSFT:0.75` → { AAPL: 0.25, MSFT: 0.75 }; malformed entries are dropped. */
export function parseWeights(value: string | null): Record<string, number> | undefined {
  const entries = (value ?? '').split(',').map(part => part.split(':')).filter(pair => pair.length === 2)
    .map(([symbol, weight]) => [symbol.trim().toUpperCase(), Number(weight)] as const).filter(([symbol, weight]) => symbol && Number.isFinite(weight));
  return entries.length ? Object.fromEntries(entries) : undefined;
}
