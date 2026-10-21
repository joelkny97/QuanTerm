/** Universe payloads (see services/api/universe.py and quanterm/universe/schema.py) and how relationships read. Pure functions for unit testing. */

export interface UniverseNode { id: string; entity?: string | null; type: string; label: string; props: Record<string, unknown>; updated_at: string | null; hop?: number; degree?: number; tier?: number }
export interface UniverseEdge { rid: string; src: string; dst: string; type: string; family: string | null; weight: number | null; props: Record<string, unknown>; step: string; updated_at: string }
export interface Neighborhood { node: UniverseNode | null; center: string; nodes: UniverseNode[]; edges: UniverseEdge[] }
export interface RelationItem { rid: string; node: UniverseNode; weight: number | null; props: Record<string, unknown>; step: string; updated_at: string }
export interface RelationGroup { type: string; direction: 'in' | 'out'; family?: string | null; title?: string; count: number; items: RelationItem[] }
export interface Entity { uid: string; node: UniverseNode; identifiers: Record<string, string[]>; relations: RelationGroup[] }
export interface SupplyChain { center: string; nodes: UniverseNode[]; edges: UniverseEdge[] }
export interface Evidence extends UniverseEdge { source_node: UniverseNode | null; target_node: UniverseNode | null; documents: UniverseNode[] }
export interface UniverseStats { nodes: Record<string, number>; edges: Record<string, number>; aliases: number; updated_at: string | null; engine: 'neo4j' | 'kuzu'; location: string }

export const TYPE_LABELS: Record<string, string> = {
  company: 'Company', private: 'Private company', person: 'Person', manager: 'Asset manager', trust: 'Fund trust', fund: 'Fund', stock: 'Stock', etf: 'ETF',
  mutual_fund: 'Mutual fund', index: 'Index', crypto: 'Crypto', macro: 'Macro', industry: 'Industry', sector: 'Sector', document: 'Filing', article: 'Article',
  social: 'Social', event: 'Event', options: 'Options', book: 'Paper book', strategy: 'Strategy', entity: 'Entity',
};

/** Node colour groups, mapped to CSS custom properties in styles. */
export const TYPE_GROUP: Record<string, string> = {
  company: 'issuer', private: 'issuer', trust: 'issuer', entity: 'issuer', person: 'people', manager: 'owners', fund: 'owners', book: 'owners', strategy: 'owners',
  stock: 'market', etf: 'market', mutual_fund: 'market', index: 'market', crypto: 'market', macro: 'market', options: 'market',
  industry: 'class', sector: 'class', article: 'media', social: 'media', event: 'media', document: 'docs',
};
export const GROUP_LABELS: Record<string, string> = {
  issuer: 'Companies', people: 'People', owners: 'Managers, funds & books', market: 'Instruments', class: 'Industries', media: 'News & events', docs: 'Filings',
};

/** Relationship families (schema.py FAMILIES) and the page section each belongs to. */
export const FAMILY_LABELS: Record<string, string> = {
  structure: 'Structure', leadership: 'Board & management', ownership: 'Ownership', supply_chain: 'Supply chain', peers: 'Competitors & partners',
  market: 'Market', media: 'News & events', portfolio: 'Books & strategies', references: 'References',
};
export type Section = 'overview' | 'leadership' | 'supply' | 'ownership' | 'structure' | 'market' | 'news' | 'references' | 'portfolio';
export const SECTION_LABELS: [Section, string][] = [['overview', 'Overview'], ['leadership', 'Leadership'], ['supply', 'Supply chain'], ['ownership', 'Ownership'],
  ['structure', 'Structure'], ['market', 'Market'], ['news', 'News & events'], ['references', 'References'], ['portfolio', 'Books & strategies']];

/** Relationship type → family, for edges that arrive without one. */
const FAMILY_OF: Record<string, string> = {
  ISSUED_BY: 'structure', SHARE_CLASS_OF: 'structure', SERIES_OF: 'structure', SUBSIDIARY_OF: 'structure', IN_INDUSTRY: 'structure', IN_SECTOR: 'structure',
  BOARD_MEMBER_OF: 'leadership', EXECUTIVE_OF: 'leadership', OWNS_STAKE: 'leadership', INSIDER_OF: 'leadership', HOLDS: 'ownership', FUND_HOLDS: 'ownership',
  SUPPLIES: 'supply_chain', COMPETES_WITH: 'peers', PARTNER_OF: 'peers', CORRELATED: 'market', COINTEGRATED: 'market', BETA_TO: 'market', HAS_OPTIONS: 'market',
  MENTIONS: 'media', CO_MENTIONED: 'media', HAS_EVENT: 'media', BOOK_HOLDS: 'portfolio', TRADES: 'portfolio', READS: 'portfolio', FILED: 'references', DISCLOSES: 'references',
};

export function familyOf(type: string, family?: string | null): string {
  return family ?? FAMILY_OF[type] ?? 'structure';
}

export function sectionOf(type: string, family?: string | null): Section {
  const found = familyOf(type, family);
  return ({ structure: 'structure', leadership: 'leadership', ownership: 'ownership', supply_chain: 'supply', peers: 'supply', market: 'market', media: 'news',
    portfolio: 'portfolio', references: 'references' } as Record<string, Section>)[found] ?? 'structure';
}

/** Fallback titles when the API does not send one ("in" = the other entity points at this one). */
const TITLES: Record<string, [string, string]> = {
  ISSUED_BY: ['Issuer', 'Listed securities'], SHARE_CLASS_OF: ['Fund', 'Share classes'], SERIES_OF: ['Trust', 'Fund series'], SUBSIDIARY_OF: ['Parent', 'Subsidiaries'],
  IN_INDUSTRY: ['Industry', 'Companies'], IN_SECTOR: ['Sector', 'Industries'], BOARD_MEMBER_OF: ['Board seats', 'Board of directors'],
  EXECUTIVE_OF: ['Executive roles', 'Executives'], OWNS_STAKE: ['Major stakes', 'Major owners (10%+)'], INSIDER_OF: ['Insider at', 'Other insiders'],
  HOLDS: ['13F holdings', 'Institutional holders (13F)'], FUND_HOLDS: ['Fund holdings', 'Held by funds'], SUPPLIES: ['Customers (downstream)', 'Suppliers (upstream)'],
  COMPETES_WITH: ['Competitors', 'Competitors'], PARTNER_OF: ['Partners', 'Partners'], CORRELATED: ['Correlated with', 'Correlated with'],
  COINTEGRATED: ['Cointegrated with', 'Cointegrated with'], BETA_TO: ['Beta to', 'Benchmark for'], MENTIONS: ['Mentions', 'In the news'],
  CO_MENTIONED: ['Mentioned with', 'Mentioned with'], HAS_EVENT: ['Events', 'Event of'], HAS_OPTIONS: ['Options', 'Options of'],
  BOOK_HOLDS: ['Positions', 'In paper books'], TRADES: ['Trades', 'Traded by strategies'], READS: ['Reads', 'Read by strategies'],
  FILED: ['Filings', 'Filed by'], DISCLOSES: ['Discloses', 'Disclosed in'],
};

export function relationTitle(type: string, direction: 'in' | 'out', title?: string): string {
  return title || (TITLES[type] ? TITLES[type][direction === 'out' ? 0 : 1] : type);
}

/** $1.2T / $34.5B / $820M / $12K. */
export function compactMoney(value: unknown): string {
  const number = typeof value === 'number' ? value : Number(value);
  if (value === null || value === undefined || !Number.isFinite(number)) return '—';
  const abs = Math.abs(number);
  for (const [size, suffix] of [[1e12, 'T'], [1e9, 'B'], [1e6, 'M'], [1e3, 'K']] as const) {
    if (abs >= size) return `${number < 0 ? '−' : ''}$${(abs / size).toFixed(abs / size >= 100 ? 0 : 1)}${suffix}`;
  }
  return `${number < 0 ? '−' : ''}$${abs.toFixed(0)}`;
}

export function compactNumber(value: unknown): string {
  const number = typeof value === 'number' ? value : Number(value);
  if (value === null || value === undefined || !Number.isFinite(number)) return '—';
  const abs = Math.abs(number);
  for (const [size, suffix] of [[1e9, 'B'], [1e6, 'M'], [1e3, 'K']] as const) if (abs >= size) return `${(number / size).toFixed(1)}${suffix}`;
  return number.toLocaleString('en-US', { maximumFractionDigits: 2 });
}

const pct = (value: unknown, digits = 0) => `${(Number(value) * 100).toFixed(digits)}%`;
const year = (value: unknown) => typeof value === 'string' ? value.slice(0, value.endsWith('-01-01') ? 4 : 10) : '';
const ROLE_LABELS: Record<string, string> = { chair: 'Chair', lead_independent: 'Lead independent director', director: 'Director' };
const SUPPLY_ROLES: Record<string, string> = { foundry: 'foundry', contract_manufacturer: 'contract manufacturer', licensor: 'licensor', distributor: 'distributor', supplier: 'supplier' };

/** How a relationship's weight and properties read in a list. */
export function relationDetail(type: string, weight: number | null, props: Record<string, unknown>): string {
  const parts: string[] = [];
  if (type === 'HOLDS' || type === 'FUND_HOLDS') {
    parts.push(compactMoney(props.value));
    if (weight !== null) parts.push(`${(weight * 100).toFixed(2)}% of portfolio`);
    if (props.call_value) parts.push(`calls ${compactMoney(props.call_value)}`);
    if (props.put_value) parts.push(`puts ${compactMoney(props.put_value)}`);
  } else if (type === 'BOARD_MEMBER_OF') {
    parts.push(ROLE_LABELS[String(props.role)] ?? 'Director');
    if (props.independent === true) parts.push('independent');
    if (props.independent === false) parts.push('not independent');
    if (Array.isArray(props.committees) && props.committees.length) parts.push((props.committees as string[]).map(name => name.replace(/ Committee$/, '')).join(', '));
    if (props.since) parts.push(`since ${year(props.since)}`);
    if (props.until) parts.push(`until ${year(props.until)}`);
  } else if (['EXECUTIVE_OF', 'OWNS_STAKE', 'INSIDER_OF'].includes(type)) {
    if (props.title) parts.push(String(props.title));
    if (type === 'OWNS_STAKE') parts.push('10%+ owner');
    if (props.since) parts.push(`since ${year(props.since)}`);
    if (props.until) parts.push(`until ${year(props.until)}`);
    if (props.total_comp) parts.push(`pay ${compactMoney(props.total_comp)}${props.comp_year ? ` (${props.comp_year})` : ''}`);
    if (props.owned_shares) parts.push(`${compactNumber(props.owned_shares)} shares`);
    if (props.bought_value_12m) parts.push(`bought ${compactMoney(props.bought_value_12m)}`);
    if (props.sold_value_12m) parts.push(`sold ${compactMoney(props.sold_value_12m)}`);
  } else if (type === 'SUPPLIES') {
    if (props.revenue_share) parts.push(`${pct(props.revenue_share)} of revenue`);
    if (props.receivables_share) parts.push(`${pct(props.receivables_share)} of receivables`);
    if (props.role) parts.push(SUPPLY_ROLES[String(props.role)] ?? String(props.role));
    if (props.single_source) parts.push('single source');
    if (props.period) parts.push(String(props.period));
  } else if (type === 'SUBSIDIARY_OF' && props.jurisdiction) parts.push(String(props.jurisdiction));
  else if (type === 'CORRELATED' && weight !== null) parts.push(`ρ ${weight.toFixed(2)}`);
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

export interface Flow { from: string; to: string; weight: number; share: string; confidence: string }

/**
 * Sankey input for a supply chain: one column per tier (suppliers of suppliers → … → company → customers → …), links
 * supplier → customer. A link without a disclosed share gets a thin weight so it still shows.
 */
export function supplyFlows(chain: SupplyChain): { nodes: { id: string; name: string; column: number; tier: number }[]; links: Flow[] } {
  const tiers = new Map(chain.nodes.map(node => [node.id, node.tier ?? 0]));
  const lowest = Math.min(0, ...tiers.values());
  const nodes = chain.nodes.map(node => ({ id: node.id, name: node.label, column: (node.tier ?? 0) - lowest, tier: node.tier ?? 0 }));
  const links = chain.edges.filter(edge => tiers.has(edge.src) && tiers.has(edge.dst) && (tiers.get(edge.src)! < tiers.get(edge.dst)!)).map(edge => {
    const revenue = Number(edge.props.revenue_share ?? 0), receivables = Number(edge.props.receivables_share ?? 0);
    const share = revenue ? `${pct(revenue)} of ${edge.src === chain.center ? 'our' : 'supplier'} revenue` : receivables ? `${pct(receivables)} of receivables` : String(edge.props.role ?? 'supplier');
    return { from: edge.src, to: edge.dst, weight: Math.max(revenue || receivables, 0.04), share, confidence: String(edge.props.confidence ?? '') };
  });
  return { nodes, links };
}
