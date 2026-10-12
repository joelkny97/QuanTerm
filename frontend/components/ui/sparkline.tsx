/** Inline SVG trend line. Color follows the first-to-last direction. */
export function Sparkline({ values, width = 84, height = 24, label }: { values: readonly number[]; width?: number; height?: number; label?: string }) {
  if (values.length < 2) return <svg className="sparkline" width={width} height={height} aria-hidden="true" />;
  const min = Math.min(...values), max = Math.max(...values);
  const span = max - min || 1;
  const points = values.map((value, index) => `${((index / (values.length - 1)) * (width - 2) + 1).toFixed(1)},${(height - 2 - ((value - min) / span) * (height - 4)).toFixed(1)}`).join(' ');
  const direction = values[values.length - 1] >= values[0] ? 'up' : 'down';
  return <svg className={`sparkline ${direction}`} width={width} height={height} viewBox={`0 0 ${width} ${height}`} role={label ? 'img' : undefined} aria-label={label} aria-hidden={label ? undefined : true}>
    <polyline points={points} fill="none" strokeWidth="1.4" strokeLinejoin="round" strokeLinecap="round" />
  </svg>;
}
