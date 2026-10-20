"use client";

import { useState } from 'react';
import { isBlockId, nextId, outputOf, referencesBefore, removeBlock, renameBlock, type Block, type BlockSpec, type Catalog, type ParamSpec, type Pipeline } from '../../lib/research';

const CATEGORIES: [BlockSpec['category'], string][] = [['transform', 'Transforms'], ['cross', 'Cross-asset'], ['company', 'Company data'], ['arithmetic', 'Arithmetic'], ['condition', 'Conditions'], ['logic', 'Logic']];

function OpSelect({ catalog, value, onChange, label }: { catalog: Catalog; value: string; onChange: (op: string) => void; label: string }) {
  return <select aria-label={label} value={value} onChange={event => onChange(event.target.value)}>
    {CATEGORIES.map(([category, name]) => <optgroup key={category} label={name}>
      {catalog.blocks.filter(spec => spec.category === category).map(spec => <option key={spec.op} value={spec.op}>{spec.label}</option>)}
    </optgroup>)}
  </select>;
}

function defaults(spec: BlockSpec, pipeline: Pipeline, index: number, catalog: Catalog, symbols: string[]): Record<string, unknown> {
  const params: Record<string, unknown> = {};
  const earlierSeries = referencesBefore(pipeline, index, catalog).filter(id => outputOf(pipeline, id, catalog) === 'series' && !catalog.fields.includes(id));
  for (const param of spec.params) {
    if (param.name === 'other') { if (earlierSeries.length) params.other = earlierSeries[earlierSeries.length - 1]; }
    else if (param.name === 'value') { if (!earlierSeries.length) params.value = 0; }
    else if (param.kind === 'symbol') params.symbol = symbols[1] ?? symbols[0] ?? '';
    else if (param.kind === 'series_list') params.inputs = referencesBefore(pipeline, index, catalog, 'bool').slice(-2);
    else if (param.default !== null && param.default !== undefined) params[param.name] = param.default;
  }
  return params;
}

function defaultInput(spec: BlockSpec, pipeline: Pipeline, index: number, catalog: Catalog): string | undefined {
  if (!spec.takes_input) return undefined;
  const wanted = spec.op === 'not' ? 'bool' : 'series';
  const earlier = pipeline.blocks.slice(0, index).filter(block => outputOf(pipeline, block.id, catalog) === wanted).map(block => block.id);
  return earlier[earlier.length - 1] ?? (wanted === 'series' ? 'close' : '');
}

function ParamControl({ param, block, index, pipeline, catalog, symbols, onChange }: {
  param: ParamSpec; block: Block; index: number; pipeline: Pipeline; catalog: Catalog; symbols: string[]; onChange: (params: Record<string, unknown>) => void;
}) {
  const value = block.params[param.name];
  const set = (next: unknown) => {
    const params = { ...block.params };
    if (next === undefined || next === '') delete params[param.name]; else params[param.name] = next;
    onChange(params);
  };
  const label = `${block.id} ${param.label}`;
  if (param.name === 'value') return null;  // Rendered together with "other".
  if (param.name === 'other') {
    const constant = !('other' in block.params);
    return <label>Compare with
      <select aria-label={`${block.id} compare with`} value={constant ? '__value' : String(value)} onChange={event => {
        const params = { ...block.params };
        if (event.target.value === '__value') { delete params.other; params.value = params.value ?? 0; }
        else { delete params.value; params.other = event.target.value; }
        onChange(params);
      }}>
        <option value="__value">Constant…</option>
        {referencesBefore(pipeline, index, catalog).filter(id => outputOf(pipeline, id, catalog) === 'series').map(id => <option key={id} value={id}>{id}</option>)}
      </select>
      {constant && <input aria-label={`${block.id} constant`} type="number" step="any" value={String(block.params.value ?? 0)} onChange={event => onChange({ ...block.params, value: Number(event.target.value) })} />}
    </label>;
  }
  if (param.kind === 'int' || param.kind === 'float') {
    return <label>{param.label}<input aria-label={label} type="number" step={param.kind === 'int' ? 1 : 'any'} min={param.min ?? undefined} max={param.max ?? undefined}
      value={value === undefined ? '' : String(value)} onChange={event => set(event.target.value === '' ? undefined : Number(event.target.value))} /></label>;
  }
  if (param.kind === 'series') {
    return <label>{param.label}<select aria-label={label} value={String(value ?? '')} onChange={event => set(event.target.value)}>
      {referencesBefore(pipeline, index, catalog).filter(id => outputOf(pipeline, id, catalog) === 'series').map(id => <option key={id} value={id}>{id}</option>)}
    </select></label>;
  }
  if (param.kind === 'symbol') {
    return <label>{param.label}<select aria-label={label} value={String(value ?? '')} onChange={event => set(event.target.value)}>
      {!symbols.includes(String(value)) && value ? <option value={String(value)}>{String(value)} (not selected)</option> : null}
      {symbols.map(symbol => <option key={symbol} value={symbol}>{symbol}</option>)}
    </select></label>;
  }
  if (param.kind === 'choice') {
    return <label>{param.label}<select aria-label={label} value={String(value ?? param.default)} onChange={event => set(event.target.value)}>
      {(param.choices ?? []).map(choice => <option key={choice} value={choice}>{choice.replace(/_/g, ' ')}</option>)}
    </select></label>;
  }
  if (param.kind === 'field') {
    return <label>{param.label}<select aria-label={label} value={String(value ?? 'close')} onChange={event => set(event.target.value)}>{catalog.fields.map(field => <option key={field}>{field}</option>)}</select></label>;
  }
  const selected = Array.isArray(value) ? value as string[] : [];
  return <fieldset className="check-list"><legend>{param.label}</legend>
    {referencesBefore(pipeline, index, catalog, 'bool').map(id => <label key={id} className="check"><input type="checkbox" checked={selected.includes(id)}
      onChange={event => set(event.target.checked ? [...selected, id] : selected.filter(item => item !== id))} />{id}</label>)}
  </fieldset>;
}

export function PipelineEditor({ pipeline, catalog, symbols, onChange, disabled }: { pipeline: Pipeline; catalog: Catalog; symbols: string[]; onChange: (pipeline: Pipeline) => void; disabled?: boolean }) {
  const [adding, setAdding] = useState('sma');
  const [names, setNames] = useState<Record<number, string>>({});
  const spec = (op: string) => catalog.blocks.find(item => item.op === op)!;

  function update(index: number, block: Block) {
    onChange({ ...pipeline, blocks: pipeline.blocks.map((item, i) => i === index ? block : item) });
  }
  function changeOp(index: number, op: string) {
    const next = spec(op);
    update(index, { id: pipeline.blocks[index].id, op, ...(next.takes_input ? { input: defaultInput(next, pipeline, index, catalog) } : {}), params: defaults(next, pipeline, index, catalog, symbols) });
  }
  function move(index: number, offset: number) {
    const blocks = [...pipeline.blocks];
    const [item] = blocks.splice(index, 1);
    blocks.splice(index + offset, 0, item);
    onChange({ ...pipeline, blocks });
  }
  function add() {
    const next = spec(adding);
    const index = pipeline.blocks.length;
    onChange({ ...pipeline, blocks: [...pipeline.blocks, { id: nextId(pipeline, adding), op: adding, ...(next.takes_input ? { input: defaultInput(next, pipeline, index, catalog) } : {}), params: defaults(next, pipeline, index, catalog, symbols) }] });
  }
  function commitName(index: number) {
    const draft = names[index];
    if (draft === undefined) return;
    const current = pipeline.blocks[index].id;
    setNames(({ [index]: _, ...rest }) => rest);
    if (draft !== current && isBlockId(draft) && !pipeline.blocks.some(block => block.id === draft) && !catalog.fields.includes(draft)) onChange(renameBlock(pipeline, current, draft));
  }

  const conditions = pipeline.blocks.filter(block => spec(block.op)?.output === 'bool').map(block => block.id);
  const numeric = pipeline.blocks.filter(block => spec(block.op)?.output === 'series').map(block => block.id);
  const setSignal = (patch: Partial<NonNullable<Pipeline['signal']>>) => {
    const signal = { mode: 'state' as const, entry: '', ...pipeline.signal, ...patch };
    onChange({ ...pipeline, signal: signal.entry ? signal : undefined });
  };

  return <fieldset className="pipeline" disabled={disabled}>
    <ol className="block-list">{pipeline.blocks.map((block, index) => {
      const blockSpec = spec(block.op);
      if (!blockSpec) return null;
      const inputs = referencesBefore(pipeline, index, catalog).filter(id => outputOf(pipeline, id, catalog) === (block.op === 'not' ? 'bool' : 'series'));
      return <li key={index} className={`block-card ${blockSpec.category}`}>
        <div className="block-head">
          <span className="block-index">{String(index + 1).padStart(2, '0')}</span>
          <input className="block-id" aria-label={`Block ${index + 1} name`} value={names[index] ?? block.id} onChange={event => setNames({ ...names, [index]: event.target.value.toLowerCase() })}
            onBlur={() => commitName(index)} onKeyDown={event => { if (event.key === 'Enter') commitName(index); }} />
          <OpSelect catalog={catalog} label={`Block ${block.id} operation`} value={block.op} onChange={op => changeOp(index, op)} />
          <div className="block-actions">
            <button type="button" className="icon-button" aria-label={`Move ${block.id} up`} disabled={index === 0} onClick={() => move(index, -1)}>↑</button>
            <button type="button" className="icon-button" aria-label={`Move ${block.id} down`} disabled={index === pipeline.blocks.length - 1} onClick={() => move(index, 1)}>↓</button>
            <button type="button" className="icon-button" aria-label={`Remove ${block.id}`} onClick={() => onChange(removeBlock(pipeline, block.id))}>×</button>
          </div>
        </div>
        <div className="block-params">
          {blockSpec.takes_input && <label>Input<select aria-label={`${block.id} input`} value={block.input ?? ''} onChange={event => update(index, { ...block, input: event.target.value })}>
            {inputs.map(id => <option key={id} value={id}>{id}</option>)}
          </select></label>}
          {blockSpec.params.map(param => <ParamControl key={param.name} param={param} block={block} index={index} pipeline={pipeline} catalog={catalog} symbols={symbols} onChange={params => update(index, { ...block, params })} />)}
        </div>
        {blockSpec.description && <p className="fineprint">{blockSpec.description}</p>}
      </li>;
    })}</ol>
    <div className="add-block">
      <OpSelect catalog={catalog} label="New block operation" value={adding} onChange={setAdding} />
      <button type="button" className="secondary" disabled={pipeline.blocks.length >= catalog.max_blocks} onClick={add}>Add block</button>
    </div>
    <div className="signal-settings">
      <div className="section-label">Signal</div>
      <label>Enter long when<select aria-label="Signal entry" value={pipeline.signal?.entry ?? ''} onChange={event => setSignal({ entry: event.target.value })}>
        <option value="">No signal (explore only)</option>{conditions.map(id => <option key={id} value={id}>{id}</option>)}
      </select></label>
      <label>Mode<select aria-label="Signal mode" value={pipeline.signal?.mode ?? 'state'} disabled={!pipeline.signal} onChange={event => setSignal({ mode: event.target.value as 'state' | 'event', ...(event.target.value === 'event' && !pipeline.signal?.exit ? { exit: conditions.find(id => id !== pipeline.signal?.entry) } : {}),
          ...(event.target.value === 'event' && pipeline.signal?.short_entry && !pipeline.signal.short_exit ? { short_exit: conditions.find(id => id !== pipeline.signal?.short_entry) } : {}),
          ...(event.target.value === 'state' ? { short_exit: undefined } : {}) })}>
        <option value="state">Hold while true</option><option value="event">Enter, then hold until exit</option>
      </select></label>
      {pipeline.signal?.mode === 'event' && <label>Exit when<select aria-label="Signal exit" value={pipeline.signal.exit ?? ''} onChange={event => setSignal({ exit: event.target.value || undefined })}>
        {conditions.map(id => <option key={id} value={id}>{id}</option>)}
      </select></label>}
      <label>Enter short when <span>optional</span><select aria-label="Signal short entry" value={pipeline.signal?.short_entry ?? ''} disabled={!pipeline.signal} onChange={event => setSignal({ short_entry: event.target.value || undefined, ...(pipeline.signal?.mode === 'event' ? { short_exit: event.target.value ? (pipeline.signal?.short_exit ?? conditions.find(id => id !== event.target.value)) : undefined } : {}) })}>
        <option value="">Never (long only)</option>{conditions.map(id => <option key={id} value={id}>{id}</option>)}
      </select></label>
      {pipeline.signal?.mode === 'event' && pipeline.signal.short_entry && <label>Cover short when<select aria-label="Signal short exit" value={pipeline.signal.short_exit ?? ''} onChange={event => setSignal({ short_exit: event.target.value || undefined })}>
        {conditions.map(id => <option key={id} value={id}>{id}</option>)}
      </select></label>}
      {pipeline.signal?.short_entry && <p className="fineprint">Short positions trade only when the backtest enables short selling.</p>}
      <label>Score for IC <span>optional</span><select aria-label="Signal score" value={pipeline.score ?? ''} onChange={event => onChange({ ...pipeline, score: event.target.value || undefined })}>
        <option value="">None</option>{numeric.map(id => <option key={id} value={id}>{id}</option>)}
      </select></label>
    </div>
  </fieldset>;
}
