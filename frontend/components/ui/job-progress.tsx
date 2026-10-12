import type { Job } from '../../lib/types';

/** Status badge with a progress bar for active jobs. */
export function JobProgress({ job }: { job: Pick<Job, 'status' | 'progress' | 'stage'> }) {
  const active = job.status === 'queued' || job.status === 'running';
  return <span className="job-progress">
    <span className={`run-state ${job.status}`}>{active && job.stage && job.stage !== job.status ? job.stage : job.status}</span>
    {active && <span className="job-bar" role="progressbar" aria-label="Job progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round((job.progress ?? 0) * 100)}><i style={{ width: `${Math.round((job.progress ?? 0) * 100)}%` }} /></span>}
  </span>;
}
