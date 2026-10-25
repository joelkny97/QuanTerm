"use client";

import { useEffect, useState } from 'react';
import { pickDefault, sourcesOf, type DataSource, type SourceCatalog, type SourceKind } from '../lib/sources';
import { loadSources } from '../lib/sources-client';

/** The one source picker every data page uses: starts on the default chosen in Settings → Data sources, shows sources that
 *  still need setup as disabled, and links to Settings. ``allowed`` narrows the list (e.g. live monitoring uses Yahoo). */
export function SourceSelect({ kinds, value, onChange, label = 'Data source', disabled, allowed, onSource }: {
  kinds: SourceKind[]; value: string; onChange: (id: string) => void; label?: string; disabled?: boolean;
  allowed?: (source: DataSource) => boolean; onSource?: (source: DataSource | undefined) => void;
}) {
  const [catalog, setCatalog] = useState<SourceCatalog | null>(null);
  useEffect(() => { loadSources().then(setCatalog).catch(() => setCatalog(null)); }, []);
  const options = sourcesOf(catalog, kinds).filter(source => !allowed || allowed(source));
  const selected = options.find(source => source.id === value);

  useEffect(() => {
    if (!catalog) return;
    if (!value || !options.some(source => source.id === value && source.configured)) {
      const next = pickDefault(catalog, kinds[0], allowed);
      if (next && next !== value) onChange(next);
    }
  }, [catalog]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { onSource?.(selected); }, [selected?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  return <label className="source-select">
    <span className="source-select-head">{label}<a className="text-link" href="/settings#data-sources" title="Settings → Data sources">Manage sources</a></span>
    <select aria-label={label} value={value} disabled={disabled || !catalog} onChange={event => onChange(event.target.value)}>
      {!catalog && <option value={value}>{value || 'Loading sources…'}</option>}
      {kinds.length > 1
        ? kinds.map(kind => <optgroup key={kind} label={kind}>{options.filter(source => source.kind === kind).map(source => <Option key={source.id} source={source} />)}</optgroup>)
        : options.map(source => <Option key={source.id} source={source} />)}
    </select>
    {selected && !selected.configured && <small className="bad">{selected.reason}</small>}
  </label>;
}

function Option({ source }: { source: DataSource }) {
  return <option value={source.id} disabled={!source.configured}>{source.label}{source.default ? ' · default' : ''}{source.configured ? '' : ' · set up in Settings'}</option>;
}
