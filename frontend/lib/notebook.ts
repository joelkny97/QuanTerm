/** ML lab notebooks (services/api/notebooks.py): runtimes, cells, outputs and background tasks. Pure helpers for unit testing. */

export type RuntimeKind = 'local' | 'colab' | 'jupyterhub' | 'jupyter';
export interface Provider { kind: RuntimeKind; label: string; fields: ('url' | 'token' | 'username')[]; purpose: 'eda' | 'training'; help: string; setup?: string }
export interface NotebookCatalog { providers: Provider[]; local_available: boolean; local_timeout: number }
export interface Runtime {
  id: string; kind: RuntimeKind; name: string; url: string | null; token_hint: string | null; purpose: 'eda' | 'training'; connected: boolean;
  server_version?: string; environment: { python?: string; cpus?: number; memory_gb?: number | null; gpu?: string | null; note?: string } | null;
}
export type Output =
  | { output_type: 'stream'; name: string; text: string }
  | { output_type: 'execute_result' | 'display_data'; data: Record<string, string | unknown>; execution_count?: number | null }
  | { output_type: 'error'; ename: string; evalue: string; traceback: string[] };
export interface Cell { id: string; type: 'code' | 'markdown'; source: string; outputs: Output[]; execution_count: number | null }
export interface Notebook { id: string; name: string; runtime_id: string; cells: Cell[]; updated_at: string }
export interface NotebookSummary { id: string; name: string; runtime_id: string; updated_at: string; cells: number }
export interface CellRun { id: string; status: 'queued' | 'running' | 'ok' | 'error' | 'interrupted' | 'skipped' | 'aborted'; outputs: Output[]; execution_count: number | null }
export interface NotebookTask {
  id: string; kind: 'run' | 'training_set' | 'import_model'; runtime_id: string; status: 'queued' | 'running' | 'succeeded' | 'failed'; error: string | null;
  cells?: CellRun[]; set?: string; rows?: number | null; path?: string; model_id?: string | null;
}
export interface RuntimeFile { name: string; path: string; type: 'file' | 'directory' | 'notebook'; size?: number | null }

export const taskDone = (task: Pick<NotebookTask, 'status'>) => task.status === 'succeeded' || task.status === 'failed';

// eslint-disable-next-line no-control-regex
const ANSI = /\u001b\[[0-9;]*[A-Za-z]/g;
/** Tracebacks from IPython are coloured with terminal escapes. */
export const stripAnsi = (text: string) => text.replace(ANSI, '');

export function newCell(type: Cell['type'] = 'code', source = ''): Cell {
  const id = Math.random().toString(36).slice(2, 10) + Date.now().toString(36).slice(-4);
  return { id, type, source, outputs: [], execution_count: null };
}

/** Sources only: outputs stay on the server (they come from runs, and plots are large). */
export const savePayload = (cells: Cell[]) => cells.map(({ id, type, source }) => ({ id, type, source }));

/** Label for a runtime's hardware: "Tesla T4, 15360 MiB · 12.7 GB RAM" or "10 CPUs · 16 GB RAM". */
export function hardware(runtime: Pick<Runtime, 'environment'>): string {
  const env = runtime.environment;
  if (!env) return '';
  if (env.note) return env.note;
  const parts = [env.gpu ? `GPU ${env.gpu}` : `${env.cpus ?? '?'} CPUs · no GPU`, env.memory_gb ? `${env.memory_gb} GB RAM` : '', env.python ? `Python ${env.python}` : ''];
  return parts.filter(Boolean).join(' · ');
}

/** "aapl-direction" — the folder name a training set gets on the runtime (mirrors the server's slug). */
export const slug = (value: string) => value.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 60) || 'training-set';

export function trainingSnippet(set: string, task: 'classification' | 'regression'): string {
  const model = task === 'classification' ? ['from sklearn.ensemble import HistGradientBoostingClassifier', 'model = HistGradientBoostingClassifier(max_iter=300)']
    : ['from sklearn.ensemble import HistGradientBoostingRegressor', 'model = HistGradientBoostingRegressor(max_iter=300)'];
  return ['import quanterm_kit as qt', model[0], '', `X, y, meta = qt.load(${JSON.stringify(set)})`, model[1],
    'oos, folds = qt.cross_validate(model, X, y, meta)   # same purged folds as QuanTerm', 'model.fit(X, y)',
    'qt.save_model(model, meta, oos=oos, folds=folds)     # then Import model'].join('\n');
}

export type MdBlock = { kind: 'heading'; level: number; text: string } | { kind: 'list'; items: string[] } | { kind: 'code'; text: string } | { kind: 'paragraph'; text: string };

/** A small markdown subset for markdown cells: headings, bullet lists, fenced code and paragraphs. Inline marks are handled when rendering. */
export function parseMarkdown(source: string): MdBlock[] {
  const blocks: MdBlock[] = [];
  const lines = source.replace(/\r\n/g, '\n').split('\n');
  for (let index = 0; index < lines.length; index++) {
    const line = lines[index];
    if (line.startsWith('```')) {
      const body: string[] = [];
      while (++index < lines.length && !lines[index].startsWith('```')) body.push(lines[index]);
      blocks.push({ kind: 'code', text: body.join('\n') });
    } else if (/^#{1,6}\s/.test(line)) {
      blocks.push({ kind: 'heading', level: line.match(/^#+/)![0].length, text: line.replace(/^#+\s*/, '') });
    } else if (/^\s*[-*]\s+/.test(line)) {
      const items = [line.replace(/^\s*[-*]\s+/, '')];
      while (index + 1 < lines.length && /^\s*[-*]\s+/.test(lines[index + 1])) items.push(lines[++index].replace(/^\s*[-*]\s+/, ''));
      blocks.push({ kind: 'list', items });
    } else if (line.trim()) {
      const text = [line];
      while (index + 1 < lines.length && lines[index + 1].trim() && !/^(#{1,6}\s|```|\s*[-*]\s+)/.test(lines[index + 1])) text.push(lines[++index]);
      blocks.push({ kind: 'paragraph', text: text.join(' ') });
    }
  }
  return blocks;
}

/** Splits text on `code` and **bold** marks: [{text, mark}]. */
export function inlineMarks(text: string): { text: string; mark: '' | 'code' | 'bold' }[] {
  return text.split(/(`[^`]+`|\*\*[^*]+\*\*)/).filter(Boolean).map(part =>
    part.startsWith('`') ? { text: part.slice(1, -1), mark: 'code' as const } : part.startsWith('**') ? { text: part.slice(2, -2), mark: 'bold' as const } : { text: part, mark: '' as const });
}
