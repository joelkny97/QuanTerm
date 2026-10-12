"use client";
import Link from 'next/link';
import { useEffect, useRef, useState } from 'react';
import { api } from '../../lib/api';
import { errorMessage } from '../../lib/format';
import type { Job } from '../../lib/types';
import { JobProgress } from '../ui/job-progress';

type Activity = { backend: 'local' | 'celery'; jobs: Job[] };
const ACTIVE = new Set(['queued', 'running']);
const KIND_LABELS: Record<string, string> = { research: 'Backtest', paper: 'Paper', research_eval: 'Research', research_stats: 'Statistics', ml_train: 'ML training', forecast: 'Forecast', research_custom: 'Custom strategy' };

/** Status-bar summary of background jobs. Polls faster only while jobs are active. */
export function JobsTray() {
  const [activity, setActivity] = useState<Activity | null>(null);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  const tray = useRef<HTMLDivElement>(null);
  const running = activity?.jobs.filter(job => ACTIVE.has(job.status)).length ?? 0;

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>;
    const controller = new AbortController();
    async function load() {
      try {
        const value = await api<Activity>('v1/job-activity', { signal: controller.signal });
        setActivity(value); setError('');
        timer = setTimeout(load, value.jobs.some(job => ACTIVE.has(job.status)) || open ? 2000 : 15000);
      } catch (error) {
        if (controller.signal.aborted) return;
        setError(errorMessage(error, 'Job status unavailable.'));
        timer = setTimeout(load, 15000);
      }
    }
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [open, revision]);

  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent) => { if (!tray.current?.contains(event.target as Node)) setOpen(false); };
    const escape = (event: KeyboardEvent) => { if (event.key === 'Escape') setOpen(false); };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', escape);
    return () => { document.removeEventListener('mousedown', close); document.removeEventListener('keydown', escape); };
  }, [open]);

  async function cancel(job: Job) {
    try {
      const base = job.kind === 'paper' ? 'v1/paper-jobs' : job.kind?.startsWith('research_') || job.kind === 'ml_train' || job.kind === 'forecast' ? 'v1/research/jobs' : 'v1/jobs';
      await api(`${base}/${job.id}/cancel`, { method: 'POST', body: '{}' });
    } catch (error) { setError(errorMessage(error)); }
    setRevision(value => value + 1);
  }

  return <div className="jobs-tray" ref={tray}>
    <button type="button" className={running ? 'busy' : ''} aria-expanded={open} aria-controls="jobs-panel" onClick={() => setOpen(value => !value)}>
      {running ? <span className="spinner" aria-hidden="true" /> : <i className="status-dot" aria-hidden="true" />}
      {running ? `${running} job${running === 1 ? '' : 's'} running` : 'Jobs idle'}
    </button>
    {open && <div id="jobs-panel" className="jobs-panel" role="dialog" aria-label="Background jobs">
      <div className="jobs-panel-head"><strong>Background jobs</strong><span>{activity?.backend === 'celery' ? 'Celery workers' : 'Local API queue'}</span></div>
      {error && <p className="empty-small negative">{error}</p>}
      {activity && activity.jobs.length ? <ul>{activity.jobs.slice(0, 8).map(job => <li key={job.id}>
        <div><strong>{job.symbol}</strong><span>{KIND_LABELS[job.kind ?? 'research'] ?? 'Job'} · {job.strategy}</span>{job.error && job.status === 'failed' && <small className="negative">{job.error}</small>}</div>
        <JobProgress job={job} />
        {ACTIVE.has(job.status) && <button type="button" className="text-button" onClick={() => void cancel(job)} aria-label={`Cancel ${job.symbol} job`}>Cancel</button>}
      </li>)}</ul> : <p className="empty-small">No recent jobs.</p>}
      <div className="jobs-panel-foot"><Link className="text-link" href="/library" onClick={() => setOpen(false)}>Library →</Link><Link className="text-link" href="/settings" onClick={() => setOpen(false)}>Workers →</Link></div>
    </div>}
  </div>;
}
