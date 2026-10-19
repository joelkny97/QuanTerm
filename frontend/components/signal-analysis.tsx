import { dateUTC, percent, tone } from '../lib/format';
import type { SignalAnalysis } from '../lib/types';
import { Panel } from './ui/panel';

/** Forward returns after each position change, signed by the decision (computed by the Python engine). */
export function SignalAnalysisView({ analysis }: { analysis?: SignalAnalysis }) {
  if (!analysis || !analysis.events.length) return <p className="empty-small">No position changes in this run.</p>;
  const horizons = analysis.horizons.map(String);
  return <>
    <Panel title="Edge by decision" subtitle="Mean forward return after each kind of change, signed by its direction, versus the same-direction average of every day">
      <div className="table-scroll"><table><thead><tr><th>Decision</th><th>Count</th>{horizons.map(h => <th key={h}>+{h} sessions</th>)}</tr></thead>
        <tbody>{analysis.summary.map(row => <tr key={row.kind}><td className="text">{row.kind}</td><td>{row.count}</td>{horizons.map(h => {
          const cell = row[h] as { mean: number | null; hit_rate: number | null; n: number };
          const base = row.baseline[h];
          return <td key={h}><span className={tone(cell.mean !== null && base !== null ? cell.mean - base : null)}>{percent(cell.mean)}</span>
            <small className="muted"> · hit {percent(cell.hit_rate, 0)} · vs {percent(base)}</small></td>;
        })}</tr>)}</tbody></table></div>
      <p className="retention">Positive means the decision paid: price rose after a long entry or fell after an exit or short. Green and red compare each mean with the baseline in the same direction.</p>
    </Panel>
    <Panel title="Signal timeline" subtitle={`${analysis.events.length} position changes`}>
      <div className="table-scroll"><table><thead><tr><th>Decided at close</th><th>Decision</th><th>Target</th><th>Price</th>{horizons.map(h => <th key={h}>+{h}</th>)}</tr></thead>
        <tbody>{analysis.events.slice().reverse().map(event => <tr key={event.time}><td>{dateUTC(event.time)}</td><td className="text">{event.kind}</td>
          <td>{percent(event.from, 0)} → {percent(event.to, 0)}</td><td>{event.price.toFixed(2)}</td>
          {horizons.map(h => <td key={h} className={tone(event.forward[h])}>{percent(event.forward[h])}</td>)}</tr>)}</tbody></table></div>
    </Panel>
  </>;
}
