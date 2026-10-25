"use client";

import { useRouter } from 'next/navigation';
import { useEffect, useMemo, useRef, useState } from 'react';
import { api, pause } from '../../lib/api';
import { DATASET_KEY, type Dataset } from '../../lib/dataset';
import { errorMessage, percent, tone } from '../../lib/format';
import type { Catalog, Diagnostics, Instrument, Pipeline } from '../../lib/research';
import type { Job } from '../../lib/types';
import { HighchartsChart } from '../highcharts-chart';
import { ErrorBanner, KpiTile } from '../ui/feedback';
import { JobProgress } from '../ui/job-progress';
import { Panel } from '../ui/panel';
import { ButtonTabs } from '../ui/tabs';
import { ColumnChart } from './charts';
import { NotebookLab, type TrainingSpec } from './notebook-lab';
import { PipelineEditor } from './pipeline-editor';

interface ModelParam { name: string; kind: 'int' | 'float' | 'choice'; default: number | string; min: number | null; max: number | null; choices: string[] | null }
interface ModelType { key: string; label: string; task: 'classification' | 'regression'; params: ModelParam[] }
interface LabelType { type: string; task: 'classification' | 'regression'; label: string; params: string[] }
interface MlCatalog { models: ModelType[]; labels: LabelType[]; schemes: string[] }
type Fold = Record<string, number | string | null>;
interface ModelRecord {
  id: string; name: string; symbol: string; task: 'classification' | 'regression'; created_at: string; model: { type: string; params: Record<string, unknown> };
  label: Record<string, unknown>; features: string[]; threshold: number; train_start: string; train_end: string; rows: number; summary: Record<string, number | null>;
  folds: Fold[]; importance: { feature: string; mean: number | null; std: number | null }[]; diagnostics: Diagnostics; calibration: { predicted: number; observed: number; count: number }[] | null;
  confusion: { tp: number; fp: number; fn: number; tn: number } | null; oos: { timestamps: string[]; score: (number | null)[]; close: (number | null)[] }; sources: Record<string, { dataset_id?: string }>; instruments: Instrument[];
}
type Summary = Pick<ModelRecord, 'id' | 'name' | 'symbol' | 'task' | 'created_at' | 'summary'> & { model: { type: string } };

const DEFAULT_FEATURES: Pipeline = { blocks: [
  { id: 'ret1', op: 'returns', input: 'close', params: { periods: 1 } },
  { id: 'mom20', op: 'momentum', input: 'close', params: { window: 20 } },
  { id: 'z20', op: 'zscore', input: 'close', params: { window: 20 } },
  { id: 'rsi14', op: 'rsi', input: 'close', params: { window: 14 } },
  { id: 'vol20', op: 'volatility', input: 'close', params: { window: 20 } },
] };
const VIEWS = [['train', 'Train in QuanTerm'], ['notebook', 'Notebook · Jupyter']] as const;
const fixed = (value: number | null | undefined, digits = 3) => value === null || value === undefined ? '—' : value.toFixed(digits);

function MlResults({ record, onStrategy, onPredict, prediction }: { record: ModelRecord; onStrategy: () => void; onPredict: () => void; prediction: string }) {
  const d = record.diagnostics;
  const classification = record.task === 'classification';
  const metricKeys = classification ? ['auc', 'accuracy', 'precision', 'recall', 'base_rate'] : ['rank_ic', 'r2', 'mae', 'mse'];
  const equity = useMemo(() => [{ label: 'Out-of-sample signal', values: d.curves.equity, color: 'series1' as const }, { label: 'Buy & hold (same dates)', values: d.curves.benchmark, color: 'series2' as const, dashed: true }], [d]);
  return <div className="results-column">
    <div className="results-heading"><div><span className="section-label">{record.model.type === 'external' ? `${String(record.model.params.class ?? 'model').split('.').pop()} · trained in a notebook on ${String(record.model.params.runtime)}` : record.model.type} · {String(record.label.type)} h={String(record.label.horizon)}</span><h2>{record.name}</h2></div>
      <div className="export-controls"><a className="secondary" href={`/assistant?ref=model:${record.id}`}>Analyze with assistant</a><button className="secondary" onClick={onPredict}>Score latest bar</button><button className="primary" onClick={onStrategy}>Backtest as strategy →</button></div></div>
    {prediction && <p className="fineprint" role="status">{prediction}</p>}
    <div className="metrics-grid">
      {classification ? <KpiTile label="Mean AUC (CV)" value={fixed(record.summary.auc)} detail={`Accuracy ${percent(record.summary.accuracy ?? null, 1)} · precision ${percent(record.summary.precision ?? null, 1)}`} tone={(record.summary.auc ?? 0.5) > 0.52 ? 'positive' : ''} />
        : <KpiTile label="Mean rank IC (CV)" value={fixed(record.summary.rank_ic)} detail={`R² ${fixed(record.summary.r2)} · MAE ${fixed(record.summary.mae, 4)}`} tone={tone(record.summary.rank_ic)} />}
      <KpiTile label="OOS signals" value={String(d.signals)} detail={`Exposure ${percent(d.exposure, 0)} · threshold ${record.threshold}`} />
      <KpiTile label="OOS hit rate (5d)" value={percent(d.horizons[1]?.hit_rate ?? null, 0)} detail={`IC ${fixed(d.ic)} vs next-bar return`} />
      <KpiTile label="OOS signal return" value={percent(d.total_return)} tone={tone(d.total_return)} detail={`Sharpe ${fixed(d.sharpe, 2)} · B&H ${percent(d.benchmark_return)}`} />
    </div>
    <div className="research-grid">
      <Panel title="Cross-validation folds" subtitle={`${record.rows} labeled rows · ${record.train_start} → ${record.train_end}`}>
        <div className="table-scroll"><table><thead><tr><th>Fold</th><th>Test window</th><th>Train</th>{metricKeys.map(key => <th key={key}>{key.replace('_', ' ')}</th>)}</tr></thead>
          <tbody>{record.folds.map(fold => <tr key={String(fold.fold)}><td>{String(fold.fold)}</td><td className="text">{String(fold.test_start)} → {String(fold.test_end)}</td><td>{String(fold.train_rows)}</td>{metricKeys.map(key => <td key={key}>{fixed(fold[key] as number | null)}</td>)}</tr>)}</tbody></table></div>
      </Panel>
      <Panel title="Feature importance" subtitle="Permutation importance on the last test fold">
        <ColumnChart title={`${record.name} feature importance`} categories={record.importance.map(item => item.feature)} series={[{ label: 'Score drop when shuffled', values: record.importance.map(item => item.mean), tone: 'series3' }]} />
      </Panel>
      <Panel title="Out-of-sample signal equity" subtitle="Predictions only from folds the model never trained on; next bar, no costs">
        <HighchartsChart title={`${record.name} out-of-sample equity`} labels={record.oos.timestamps} series={equity} />
      </Panel>
      {classification && record.calibration && record.confusion ? <Panel title="Calibration & confusion" subtitle={`At threshold ${record.threshold}`}>
        <ColumnChart title={`${record.name} calibration`} percent categories={record.calibration.map(point => `${(point.predicted * 100).toFixed(0)}% (n=${point.count})`)}
          series={[{ label: 'Mean predicted', values: record.calibration.map(point => point.predicted), tone: 'series2' }, { label: 'Observed rate', values: record.calibration.map(point => point.observed), tone: 'series1' }]} />
        <div className="confusion" role="table" aria-label="Confusion matrix">
          <span /><b>Actual up</b><b>Actual not up</b>
          <b>Predicted long</b><span className="ok">{record.confusion.tp}</span><span className="bad">{record.confusion.fp}</span>
          <b>Predicted flat</b><span className="bad">{record.confusion.fn}</span><span className="ok">{record.confusion.tn}</span>
        </div>
      </Panel> : <Panel title="Forward returns after OOS entries"><div className="table-scroll"><table><thead><tr><th>Horizon</th><th>Hit rate</th><th>Mean</th><th>Baseline</th></tr></thead>
        <tbody>{d.horizons.map(h => <tr key={h.horizon}><td>{h.horizon} bars</td><td>{percent(h.hit_rate, 1)}</td><td>{percent(h.mean_return)}</td><td>{percent(h.baseline_return)}</td></tr>)}</tbody></table></div></Panel>}
    </div>
  </div>;
}

export function MlLab({ catalog, instruments, start, end }: { catalog: Catalog; instruments: Instrument[]; start: string; end: string }) {
  const router = useRouter();
  const [ml, setMl] = useState<MlCatalog | null>(null);
  const [features, setFeatures] = useState<Pipeline>(DEFAULT_FEATURES);
  const [selected, setSelected] = useState<string[] | null>(null);
  const [labelType, setLabelType] = useState('direction');
  const [horizon, setHorizon] = useState(5);
  const [labelThreshold, setLabelThreshold] = useState(0);
  const [profit, setProfit] = useState(2);
  const [stop, setStop] = useState(1);
  const [modelType, setModelType] = useState('gradient_boosting');
  const [params, setParams] = useState<Record<string, number | string>>({});
  const [scheme, setScheme] = useState('walk_forward');
  const [splits, setSplits] = useState(5);
  const [threshold, setThreshold] = useState(0.55);
  const [name, setName] = useState('');
  const [job, setJob] = useState<Job | null>(null);
  const [record, setRecord] = useState<ModelRecord | null>(null);
  const [saved, setSaved] = useState<Summary[]>([]);
  const [prediction, setPrediction] = useState('');
  const [error, setError] = useState('');
  const [view, setView] = useState<'train' | 'notebook'>('train');
  const abort = useRef<AbortController | null>(null);
  const busy = job?.status === 'queued' || job?.status === 'running';

  useEffect(() => {
    Promise.all([api<MlCatalog>('v1/ml/catalog'), api<{ models: Summary[] }>('v1/ml/models')]).then(([value, list]) => { setMl(value); setSaved(list.models); }).catch(e => setError(errorMessage(e)));
    return () => abort.current?.abort();
  }, []);

  const task = ml?.labels.find(label => label.type === labelType)?.task ?? 'classification';
  const modelChoices = ml?.models.filter(model => model.task === task) ?? [];
  const model = modelChoices.find(item => item.key === modelType) ?? modelChoices[0];
  const numeric = features.blocks.filter(block => catalog.blocks.find(spec => spec.op === block.op)?.output === 'series').map(block => block.id);
  const chosen = (selected ?? numeric).filter(id => numeric.includes(id));

  useEffect(() => { if (model && model.key !== modelType) { setModelType(model.key); setParams({}); } }, [model, modelType]);
  useEffect(() => { setThreshold(task === 'classification' ? 0.55 : 0); }, [task]);

  async function openModel(id: string) {
    if (!id) return;
    try { setRecord(await api<ModelRecord>(`v1/ml/models/${id}`)); setPrediction(''); }
    catch (e) { setError(errorMessage(e)); }
  }

  function requestBody() {
    const label = { type: labelType, horizon, ...(labelType === 'direction' ? { threshold: labelThreshold } : {}), ...(labelType === 'triple_barrier' ? { profit, stop } : {}) };
    return { name: name || undefined, instruments, start, end, features_pipeline: features, features: chosen, label, threshold,
      model: { type: model!.key, params: Object.fromEntries(model!.params.map(param => [param.name, params[param.name] ?? param.default])) }, validation: { scheme, splits } };
  }

  async function trainModel() {
    if (!model) return;
    abort.current?.abort();
    const controller = new AbortController(); abort.current = controller;
    setError(''); setRecord(null); setPrediction('');
    const body = requestBody();
    try {
      const submitted = await api<Job>('v1/ml/train', { method: 'POST', body: JSON.stringify(body), signal: controller.signal });
      setJob(submitted);
      for (let attempt = 0; attempt < 900; attempt++) {
        await pause(attempt < 10 ? 300 : 800, controller.signal);
        const current = await api<Job & { result?: { model_id: string } }>(`v1/research/jobs/${submitted.id}`, { signal: controller.signal });
        setJob(current);
        if (current.status === 'succeeded' && current.result) { await openModel(current.result.model_id); setSaved((await api<{ models: Summary[] }>('v1/ml/models')).models); return; }
        if (current.status === 'failed') throw new Error(current.error || 'Training failed.');
        if (current.status === 'cancelled') throw new Error('Training was cancelled.');
      }
    } catch (e) { if (!controller.signal.aborted) setError(errorMessage(e, 'Training failed.')); }
  }

  async function predict() {
    if (!record) return;
    try {
      const value = await api<{ as_of: string; score: number; signal: string }>(`v1/ml/models/${record.id}/predict`, { method: 'POST', body: JSON.stringify({ instruments: record.instruments }) });
      setPrediction(`Latest bar ${value.as_of}: score ${value.score.toFixed(3)} → ${value.signal.toUpperCase()}`);
    } catch (e) { setError(errorMessage(e)); }
  }

  async function toStrategy() {
    if (!record) return;
    try {
      const strategy = await api<{ id: string }>(`v1/ml/models/${record.id}/to-strategy`, { method: 'POST', body: JSON.stringify({ name: record.name }) });
      const datasetId = record.instruments[0]?.dataset_id ?? record.sources[record.symbol]?.dataset_id;
      if (datasetId) {
        const dataset = await api<Dataset>(`v1/datasets/${datasetId}`);
        if (dataset.rows.length <= 2000) sessionStorage.setItem(DATASET_KEY, JSON.stringify({ rows: dataset.rows, symbol: record.symbol, name: `${record.symbol} · model dataset` }));
      }
      router.push(`/backtest?strategy=${strategy.id}&symbol=${encodeURIComponent(record.symbol)}`);
    } catch (e) { setError(errorMessage(e, 'Unable to create a model strategy.')); }
  }

  if (!ml) return error ? <ErrorBanner>{error}</ErrorBanner> : <p className="fineprint">Loading model catalog…</p>;
  const trainingName = name || `${instruments[0]?.symbol ?? ''} ${labelType} model`.trim();
  const training: TrainingSpec | null = model && chosen.length && instruments.length ? {
    request: requestBody(), name: trainingName, task,
    summary: `${instruments.map(item => item.symbol).join(', ')} · ${chosen.length} feature${chosen.length === 1 ? '' : 's'} (${chosen.join(', ')}) · ${labelType} label, ${horizon}-bar horizon · ${scheme.replace('_', ' ')} ${splits} splits · ${start || 'all'} → ${end || 'latest'}`,
  } : null;
  const tabs = <ButtonTabs label="Model workflow" items={VIEWS} active={view} onSelect={setView} disabled={busy} />;
  if (view === 'notebook') return <>
    {tabs}
    <NotebookLab training={training} onImported={id => { void openModel(id); void api<{ models: Summary[] }>('v1/ml/models').then(list => setSaved(list.models)); setView('train'); }} />
  </>;
  return <>
    {tabs}
    {error && <ErrorBanner onDismiss={() => setError('')}>{error}</ErrorBanner>}
    <Panel title="Features" subtitle={`Blocks computed on ${instruments[0]?.symbol ?? 'the primary instrument'}; external blocks can bring in FRED or other instruments`}>
      <PipelineEditor pipeline={features} catalog={catalog} symbols={instruments.map(item => item.symbol)} onChange={value => setFeatures({ blocks: value.blocks })} disabled={busy} />
      <fieldset className="check-list feature-pick" disabled={busy}><legend>Use as model inputs</legend>
        {numeric.map(id => <label key={id} className="check"><input type="checkbox" checked={chosen.includes(id)} onChange={event => setSelected(event.target.checked ? [...chosen, id] : chosen.filter(item => item !== id))} />{id}</label>)}
      </fieldset>
    </Panel>
    <Panel title="Label, model & validation">
      <fieldset className="book-form" disabled={busy}>
        <label>Label<select aria-label="Label type" value={labelType} onChange={e => setLabelType(e.target.value)}>{ml.labels.map(item => <option key={item.type} value={item.type}>{item.label}</option>)}</select></label>
        <label>Horizon <span>bars</span><input aria-label="Label horizon" type="number" min={1} max={120} value={horizon} onChange={e => setHorizon(Number(e.target.value))} /></label>
        {labelType === 'direction' && <label>Up-move threshold <span>return</span><input type="number" step="0.001" value={labelThreshold} onChange={e => setLabelThreshold(Number(e.target.value))} /></label>}
        {labelType === 'triple_barrier' && <><label>Profit <span>σ</span><input type="number" step="0.1" value={profit} onChange={e => setProfit(Number(e.target.value))} /></label><label>Stop <span>σ</span><input type="number" step="0.1" value={stop} onChange={e => setStop(Number(e.target.value))} /></label></>}
        <label>Model<select aria-label="Model type" value={model?.key ?? ''} onChange={e => { setModelType(e.target.value); setParams({}); }}>{modelChoices.map(item => <option key={item.key} value={item.key}>{item.label}</option>)}</select></label>
        {model?.params.map(param => <label key={param.name}>{param.name.replace(/_/g, ' ')}{param.kind === 'choice'
          ? <select value={String(params[param.name] ?? param.default)} onChange={e => setParams({ ...params, [param.name]: e.target.value })}>{param.choices?.map(choice => <option key={choice}>{choice}</option>)}</select>
          : <input type="number" step={param.kind === 'int' ? 1 : 'any'} min={param.min ?? undefined} max={param.max ?? undefined} value={String(params[param.name] ?? param.default)} onChange={e => setParams({ ...params, [param.name]: Number(e.target.value) })} />}</label>)}
        <label>Validation<select aria-label="Validation scheme" value={scheme} onChange={e => setScheme(e.target.value)}><option value="walk_forward">Walk-forward (expanding)</option><option value="purged_kfold">Purged k-fold + embargo</option></select></label>
        <label>Splits<input type="number" min={2} max={20} value={splits} onChange={e => setSplits(Number(e.target.value))} /></label>
        <label>Signal threshold <span>{task === 'classification' ? 'probability' : 'predicted return'}</span><input aria-label="Signal threshold" type="number" step="0.01" value={threshold} onChange={e => setThreshold(Number(e.target.value))} /></label>
        <label>Model name<input value={name} maxLength={80} placeholder={`${instruments[0]?.symbol ?? ''} ${labelType} model`} onChange={e => setName(e.target.value)} /></label>
        <p className="fineprint">Labels use future prices; folds purge overlapping labels and embargo {Math.max(horizon, 0)} bars, so metrics are out-of-sample. Features never see future bars.</p>
      </fieldset>
    </Panel>
    <div className="results-heading">
      <div className="order-actions">
        <button type="button" className="primary" disabled={busy || !chosen.length || !model} onClick={() => void trainModel()}>{busy ? 'Training…' : 'Train & validate'}</button>
        {busy && job && <button type="button" className="secondary" onClick={() => void api(`v1/research/jobs/${job.id}/cancel`, { method: 'POST', body: '{}' }).catch(e => setError(errorMessage(e)))}>Cancel</button>}
        {job && <JobProgress job={job} />}
      </div>
      <label className="template-picker">Saved models<select aria-label="Saved models" value={record?.id ?? ''} onChange={e => void openModel(e.target.value)}>
        <option value="">Open a model…</option>{saved.map(item => <option key={item.id} value={item.id}>{item.name} · {item.symbol} · {new Date(item.created_at).toLocaleDateString()}</option>)}
      </select></label>
    </div>
    {record && <MlResults key={record.id} record={record} onStrategy={() => void toStrategy()} onPredict={() => void predict()} prediction={prediction} />}
  </>;
}
