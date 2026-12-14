import { api } from './api';
import type { SourceCatalog } from './sources';

let cached: Promise<SourceCatalog> | null = null;

/** The source list, fetched once per page load and shared by every picker; call refreshSources() after changing settings. */
export function loadSources(): Promise<SourceCatalog> {
  cached ??= api<SourceCatalog>('v1/sources').catch(error => { cached = null; throw error; });
  return cached;
}

export function refreshSources() { cached = null; }
