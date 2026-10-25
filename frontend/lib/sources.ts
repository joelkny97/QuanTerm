/** Data sources (GET v1/data-sources and v1/sources): one catalog for every page's source picker and Settings → Data sources.
 *  Pure types and helpers; fetching lives in sources-client.ts. */

export type SourceKind = 'history' | 'quotes' | 'options' | 'stream';
export interface DataSource {
  id: string; label: string; provider: string; provider_label?: string; kind: SourceKind; configured: boolean; reason?: string | null;
  intervals?: string[]; adjusted?: boolean; default?: boolean;
}
export interface Provider {
  key: string; label: string; capabilities: string[]; summary: string; website: string; signup: string; limits: string; enabled: boolean;
  status: 'ready' | 'needs_key' | 'optional' | 'off'; sources: string[];
  credential: { label: string; env: string; required: boolean; secret: boolean; origin: 'settings' | 'environment' | null; hint: string | null } | null;
}
export interface SourceCatalog { sources: DataSource[]; defaults: Record<SourceKind, string> }
export interface SourceSettings extends SourceCatalog { providers: Provider[]; kinds: SourceKind[]; can_manage: boolean }

export const sourcesOf = (catalog: SourceCatalog | null, kinds: SourceKind[]) => (catalog?.sources ?? []).filter(source => kinds.includes(source.kind));

/** The configured default for a kind when it is usable, else the first usable source. */
export function pickDefault(catalog: SourceCatalog, kind: SourceKind, allowed: (source: DataSource) => boolean = () => true): string {
  const usable = catalog.sources.filter(source => source.kind === kind && source.configured && allowed(source));
  return usable.find(source => source.id === catalog.defaults[kind])?.id ?? usable[0]?.id ?? catalog.defaults[kind];
}

export const STATUS_LABELS: Record<Provider['status'], string> = { ready: 'Ready', needs_key: 'Needs a key', optional: 'Works without a key', off: 'Turned off' };
