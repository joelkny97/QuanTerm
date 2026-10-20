/** Relationship graph payloads (see services/api/graph.py). */

export interface GraphNode { id: string; type: string; label: string; props: Record<string, unknown>; updated_at: string | null; hop?: number; degree?: number }
export interface GraphEdge { src: string; dst: string; type: string; weight: number | null; props: Record<string, unknown>; step: string; updated_at: string }
export interface Neighborhood { node: GraphNode | null; center: string; nodes: GraphNode[]; edges: GraphEdge[] }
export interface GraphStats { nodes: Record<string, number>; edges: Record<string, number>; updated_at: string | null; engine: 'neo4j' | 'kuzu'; location: string }
export interface GraphCatalog { node_types: string[]; edge_types: string[]; steps: string[] }

export const EDGE_LABELS: Record<string, string> = {
  IN_INDUSTRY: 'Industry', IN_SECTOR: 'Sector', CORRELATED: 'Correlated', COINTEGRATED: 'Cointegrated pair', BETA_TO: 'Beta to market',
  MENTIONS: 'Mentioned in', CO_MENTIONED: 'Mentioned together', HAS_EVENT: 'Events', HAS_OPTIONS: 'Options', HOLDS: 'Held by', TRADES: 'Traded by',
  READS: 'Read by strategy', OPTION_ON: 'Option on',
};

/** Instrument symbol of a node id (stock:AAPL → AAPL), or null for other node kinds. */
export function symbolOf(id: string): string | null {
  const [kind, key] = id.split(/:(.*)/s);
  return ['stock', 'etf', 'index', 'crypto', 'macro'].includes(kind) ? key : null;
}

/** How an edge's weight reads for its type. */
export function weightLabel(edge: GraphEdge): string {
  if (edge.weight === null) return '—';
  if (edge.type === 'CORRELATED') return `ρ ${edge.weight.toFixed(2)}`;
  if (edge.type === 'BETA_TO') return `β ${edge.weight.toFixed(2)}`;
  if (edge.type === 'COINTEGRATED') return `p ${Number(edge.props.p_value ?? 1 - edge.weight).toFixed(3)}`;
  if (edge.type === 'CO_MENTIONED') return `${edge.weight} items`;
  if (edge.type === 'HOLDS' || edge.type === 'TRADES') return `${(edge.weight * 100).toFixed(1)}%`;
  if (edge.type === 'HAS_OPTIONS') return `IV ${(edge.weight * 100).toFixed(1)}%`;
  if (edge.type === 'MENTIONS') return edge.src.startsWith('social:') ? `${edge.weight} posts` : `sentiment ${edge.weight.toFixed(2)}`;
  return '';
}
