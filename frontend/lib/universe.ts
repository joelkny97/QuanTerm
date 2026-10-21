/** Universe payloads (see services/api/universe.py) and how relationships read. Pure functions for unit testing. */

export interface UniverseNode { id: string; type: string; label: string; props: Record<string, unknown>; updated_at: string | null; hop?: number; degree?: number }
export interface UniverseEdge { src: string; dst: string; type: string; weight: number | null; props: Record<string, unknown>; step: string; updated_at: string }
export interface Neighborhood { node: UniverseNode | null; center: string; nodes: UniverseNode[]; edges: UniverseEdge[] }
export interface RelationItem { node: UniverseNode; weight: number | null; props: Record<string, unknown>; step: string; updated_at: string }
export interface RelationGroup { type: string; direction: 'in' | 'out'; count: number; items: RelationItem[] }
export interface Entity { uid: string; node: UniverseNode; identifiers: Record<string, string[]>; relations: RelationGroup[] }
export interface UniverseStats { nodes: Record<string, number>; edges: Record<string, number>; aliases: number; updated_at: string | null; engine: 'neo4j' | 'kuzu'; location: string }

export const TYPE_LABELS: Record<string, string> = {
  company: 'Company', person: 'Person', manager: 'Asset manager', trust: 'Fund trust', fund: 'Fund', stock: 'Stock', etf: 'ETF', mutual_fund: 'Mutual fund',
  index: 'Index', crypto: 'Crypto', macro: 'Macro', industry: 'Industry', sector: 'Sector', article: 'Article', social: 'Social', event: 'Event',
  options: 'Options', book: 'Paper book', strategy: 'Strategy', entity: 'Entity',
};

/** Node colour groups, mapped to CSS custom properties in styles. */
export const TYPE_GROUP: Record<string, string> = {
  company: 'issuer', trust: 'issuer', entity: 'issuer', person: 'people', manager: 'owners', fund: 'owners', book: 'owners', strategy: 'owners',
  stock: 'market', etf: 'market', mutual_fund: 'market', index: 'market', crypto: 'market', macro: 'market', options: 'market',
  industry: 'class', sector: 'class', article: 'media', social: 'media', event: 'media',
};
export const GROUP_LABELS: Record<string, string> = { issuer: 'Companies & trusts', people: 'People', owners: 'Managers, funds & books', market: 'Instruments', class: 'Industries', media: 'News & events' };

/** Section titles for a relationship seen from the entity on screen ("in" = the other node points at this one). */
const RELATIONS: Record<string, [string, string]> = {
  ISSUED_BY: ['Issuer', 'Listed securities'], SHARE_CLASS_OF: ['Fund', 'Share classes'], SERIES_OF: ['Trust', 'Fund series'],
  IN_INDUSTRY: ['Industry', 'Companies'], IN_SECTOR: ['Sector', 'Industries'],
  DIRECTOR_OF: ['Director at', 'Directors'], OFFICER_OF: ['Officer at', 'Officers'], OWNS_10PCT: ['Owns 10%+ of', '10% owners'], INSIDER_OF: ['Insider at', 'Other insiders'],
  HOLDS: ['13F holdings', 'Institutional holders (13F)'], FUND_HOLDS: ['Fund holdings', 'Held by funds'],
  CORRELATED: ['Correlated with', 'Correlated with'], COINTEGRATED: ['Cointegrated with', 'Cointegrated with'], BETA_TO: ['Beta to', 'Benchmark for'],
  MENTIONS: ['Mentions', 'In the news'], CO_MENTIONED: ['Mentioned with', 'Mentioned with'], HAS_EVENT: ['Events', 'Event of'], HAS_OPTIONS: ['Options', 'Options of'],
  BOOK_HOLDS: ['Positions', 'In paper books'], TRADES: ['Trades', 'Traded by strategies'], READS: ['Reads', 'Read by strategies'],
};

export function relationTitle(type: string, direction: 'in' | 'out'): string {
  const pair = RELATIONS[type];
  return pair ? pair[direction === 'out' ? 0 : 1] : type;
}

/** Where a relationship group belongs on the entity page. */
export function relationSection(type: string): 'people' | 'ownership' | 'structure' | 'market' | 'news' | 'portfolio' {
  if (['DIRECTOR_OF', 'OFFICER_OF', 'OWNS_10PCT', 'INSIDER_OF'].includes(type)) return 'people';
  if (['HOLDS', 'FUND_HOLDS'].includes(type)) return 'ownership';
  if (['CORRELATED', 'COINTEGRATED', 'BETA_TO', 'HAS_OPTIONS'].includes(type)) return 'market';
  if (['MENTIONS', 'CO_MENTIONED', 'HAS_EVENT'].includes(type)) return 'news';
  if (['BOOK_HOLDS', 'TRADES', 'READS'].includes(type)) return 'portfolio';
  return 'structure';
}

/** $1.2T / $34.5B / $820M / $12K. */
export function compactMoney(value: unknown): string {
  const number = typeof value === 'number' ? value : Number(value);
  if (!Number.isFinite(number)) return '—';
  const abs = Math.abs(number);
  for (const [size, suffix] of [[1e12, 'T'], [1e9, 'B'], [1e6, 'M'], [1e3, 'K']] as const) {
    if (abs >= size) return `${number < 0 ? '−' : ''}$${(abs / size).toFixed(abs / size >= 100 ? 0 : 1)}${suffix}`;
  }
  return `${number < 0 ? '−' : ''}$${abs.toFixed(0)}`;
}

export function compactNumber(value: unknown): string {
  const number = typeof value === 'number' ? value : Number(value);
  if (!Number.isFinite(number)) return '—';
  const abs = Math.abs(number);
  for (const [size, suffix] of [[1e9, 'B'], [1e6, 'M'], [1e3, 'K']] as const) if (abs >= size) return `${(number / size).toFixed(1)}${suffix}`;
  return number.toLocaleString('en-US', { maximumFractionDigits: 2 });
}

/** How a relationship's weight and properties read in a list. */
export function relationDetail(type: string, weight: number | null, props: Record<string, unknown>): string {
  const parts: string[] = [];
  if (type === 'HOLDS' || type === 'FUND_HOLDS') {
    parts.push(compactMoney(props.value));
    if (weight !== null) parts.push(`${(weight * 100).toFixed(2)}% of portfolio`);
    if (props.call_value) parts.push(`calls ${compactMoney(props.call_value)}`);
    if (props.put_value) parts.push(`puts ${compactMoney(props.put_value)}`);
  } else if (['DIRECTOR_OF', 'OFFICER_OF', 'OWNS_10PCT', 'INSIDER_OF'].includes(type)) {
    if (props.title) parts.push(String(props.title));
    if (props.owned_shares) parts.push(`${compactNumber(props.owned_shares)} shares`);
    if (props.bought_value_12m) parts.push(`bought ${compactMoney(props.bought_value_12m)}`);
    if (props.sold_value_12m) parts.push(`sold ${compactMoney(props.sold_value_12m)}`);
  } else if (type === 'CORRELATED' && weight !== null) parts.push(`ρ ${weight.toFixed(2)}`);
  else if (type === 'BETA_TO' && weight !== null) parts.push(`β ${weight.toFixed(2)}`);
  else if (type === 'COINTEGRATED') {
    parts.push(`p ${Number(props.p_value ?? 1 - (weight ?? 0)).toFixed(3)}`);
    if (props.half_life_days) parts.push(`half-life ${props.half_life_days}d`);
    if (props.hedge_ratio) parts.push(`hedge ${props.hedge_ratio}`);
  } else if (type === 'CO_MENTIONED' && weight !== null) parts.push(`${weight} items`);
  else if (type === 'MENTIONS' && weight !== null) parts.push(`sentiment ${weight.toFixed(2)}`);
  else if ((type === 'BOOK_HOLDS' || type === 'TRADES') && weight !== null) parts.push(`${(weight * 100).toFixed(1)}%`);
  else if (type === 'HAS_OPTIONS' && weight !== null) parts.push(`IV ${(weight * 100).toFixed(1)}%`);
  return parts.join(' · ');
}

/** The tradable symbol behind a node, if any (ticker:AAPL → AAPL; a company → its first ticker). */
export function symbolOf(node: Pick<UniverseNode, 'id' | 'props'>): string | null {
  if (node.id.startsWith('ticker:')) return node.id.slice(7);
  const tickers = node.props.tickers;
  return Array.isArray(tickers) && typeof tickers[0] === 'string' ? tickers[0] : null;
}

/** Link to the universe page for a node or any identifier. */
export const universeHref = (id: string) => `/universe?id=${encodeURIComponent(id)}`;
