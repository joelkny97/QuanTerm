"use client";

import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { ButtonTabs } from './ui/tabs';

export type StrategySource = 'builtin' | 'saved' | 'sdk' | 'model';
export const STRATEGY_SOURCES = [['builtin', 'Built-in'], ['saved', 'Saved'], ['sdk', 'SDK module'], ['model', 'ML model']] as const;

interface SdkStrategy { key: string; name: string; description: string; universe: string[]; allow_short?: boolean; params: { name: string; kind: string; default: unknown }[] }
interface ModelSummary { id: string; name: string; symbol: string; task: string; summary?: { auc?: number | null } }

export function SourceTabs({ value, onChange, disabled }: { value: StrategySource; onChange: (value: StrategySource) => void; disabled?: boolean }) {
  return <ButtonTabs label="Strategy source" items={STRATEGY_SOURCES} active={value} onSelect={onChange} disabled={disabled} />;
}

/** Pick a local SDK module and its parameters; reports a {kind: 'custom'} definition. */
export function SdkStrategyPicker({ onDefinition }: { onDefinition: (definition: Record<string, unknown> | null, label: string) => void }) {
  const [strategies, setStrategies] = useState<SdkStrategy[] | null>(null);
  const [key, setKey] = useState('');
  const [params, setParams] = useState<Record<string, unknown>>({});
  useEffect(() => { api<{ strategies: SdkStrategy[] }>('v1/sdk/strategies').then(value => { setStrategies(value.strategies); if (value.strategies[0]) choose(value.strategies[0]); }).catch(() => setStrategies([])); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const chosen = strategies?.find(item => item.key === key);
  function choose(item?: SdkStrategy) {
    setKey(item?.key ?? '');
    const defaults = Object.fromEntries((item?.params ?? []).map(param => [param.name, param.default]));
    setParams(defaults);
    onDefinition(item ? { kind: 'custom', key: item.key, params: defaults } : null, item?.name ?? '');
  }
  function update(name: string, value: unknown) {
    const next = { ...params, [name]: value };
    setParams(next);
    if (chosen) onDefinition({ kind: 'custom', key: chosen.key, params: next }, chosen.name);
  }
  if (strategies === null) return <p className="fineprint">Loading strategy modules…</p>;
  if (!strategies.length) return <p className="fineprint">No modules in user_strategies/. Create one with <code>quanterm-sdk new my_idea</code>.</p>;
  return <>
    <label>Module<select aria-label="SDK module" value={key} onChange={e => choose(strategies.find(item => item.key === e.target.value))}>{strategies.map(item => <option key={item.key} value={item.key}>{item.name}</option>)}</select></label>
    {chosen && <p className="fineprint">{chosen.description}{chosen.universe.length ? ` Reads ${chosen.universe.join(', ')} (fetched automatically).` : ''}{chosen.allow_short ? ' May go short when short selling is allowed.' : ''}</p>}
    <div className="field-pair wrap">{chosen?.params.map(param => <label key={param.name}>{param.name.replace(/_/g, ' ')}{param.kind === 'bool'
      ? <select aria-label={`Parameter ${param.name}`} value={String(params[param.name])} onChange={e => update(param.name, e.target.value === 'true')}><option value="true">true</option><option value="false">false</option></select>
      : <input aria-label={`Parameter ${param.name}`} type={param.kind === 'str' ? 'text' : 'number'} step={param.kind === 'int' ? 1 : 'any'} value={String(params[param.name] ?? '')}
          onChange={e => update(param.name, param.kind === 'str' ? e.target.value : Number(e.target.value))} />}</label>)}</div>
  </>;
}

/** Pick a registered ML model; reports a {kind: 'model'} definition. */
export function ModelStrategyPicker({ onDefinition }: { onDefinition: (definition: Record<string, unknown> | null, label: string) => void }) {
  const [models, setModels] = useState<ModelSummary[] | null>(null);
  const [id, setId] = useState('');
  const [threshold, setThreshold] = useState('');
  useEffect(() => { api<{ models: ModelSummary[] }>('v1/ml/models').then(value => { setModels(value.models); if (value.models[0]) pick(value.models[0].id, ''); }).catch(() => setModels([])); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  function pick(model: string, level: string) {
    setId(model); setThreshold(level);
    const found = models?.find(item => item.id === model);
    onDefinition(model ? { kind: 'model', model_id: model, ...(level !== '' ? { threshold: Number(level) } : {}) } : null, found?.name ?? 'ML model');
  }
  if (models === null) return <p className="fineprint">Loading models…</p>;
  if (!models.length) return <p className="fineprint">No registered models yet. Train one in Research › ML model.</p>;
  return <>
    <label>Model<select aria-label="ML model" value={id} onChange={e => pick(e.target.value, threshold)}>{models.map(item => <option key={item.id} value={item.id}>{item.name} · {item.symbol}{item.summary?.auc ? ` · AUC ${item.summary.auc.toFixed(2)}` : ''}</option>)}</select></label>
    <label>Signal threshold <span>optional</span><input aria-label="Model threshold" type="number" step="0.01" placeholder="model default" value={threshold} onChange={e => pick(id, e.target.value)} /></label>
  </>;
}
