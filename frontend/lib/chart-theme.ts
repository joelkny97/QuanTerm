"use client";
import { useSyncExternalStore } from 'react';

/** Chart colors resolved from the CSS tokens in styles/tokens.css. */
export interface ChartColors {
  font: string; ink: string; muted: string; grid: string; line: string; surface: string; surface2: string;
  series1: string; series2: string; series3: string; up: string; down: string; upVolume: string; downVolume: string;
}

const TOKENS: Record<keyof ChartColors, string> = {
  font: '--font-ui', ink: '--ink', muted: '--chart-axis', grid: '--chart-grid', line: '--line', surface: '--surface', surface2: '--surface-2',
  series1: '--chart-1', series2: '--chart-2', series3: '--chart-3', up: '--up', down: '--down', upVolume: '--chart-up-volume', downVolume: '--chart-down-volume',
};

/** Dark-theme values for server rendering; must match styles/tokens.css. */
const SERVER: ChartColors = {
  font: 'Inter, ui-sans-serif, system-ui, sans-serif', ink: '#dce4ed', muted: '#7b8a9b', grid: '#1b2531', line: '#222e3c', surface: '#10161e', surface2: '#151d27',
  series1: '#5aa9ff', series2: '#8b97a8', series3: '#f2a33a', up: '#2ec27e', down: '#ff5f5f', upVolume: '#1f6a48', downVolume: '#7a3030',
};

const cache = new Map<string, ChartColors>();

function snapshot(): ChartColors {
  const root = document.documentElement;
  const key = root.dataset.theme ?? 'dark';
  let colors = cache.get(key);
  if (!colors) {
    const style = getComputedStyle(root);
    colors = Object.fromEntries(Object.entries(TOKENS).map(([name, token]) => [name, style.getPropertyValue(token).trim() || SERVER[name as keyof ChartColors]])) as unknown as ChartColors;
    cache.set(key, colors);
  }
  return colors;
}

function subscribe(onChange: () => void) {
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  return () => observer.disconnect();
}

/** Re-renders chart owners only when the theme changes. */
export function useChartColors(): ChartColors {
  return useSyncExternalStore(subscribe, snapshot, () => SERVER);
}
