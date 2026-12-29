const PATHS: Record<string, string> = {
  markets: 'M3 17l5-6 4 4 8-9M15 6h5v5',
  backtest: 'M4 4v16h16M8 14l3-3 3 2 5-6',
  research: 'M9 3h6M10 3v6l-5 9a2 2 0 002 3h10a2 2 0 002-3l-5-9V3M7.5 15h9',
  portfolio: 'M4 8h16v11H4zM9 8V5h6v3M4 13h16',
  forecast: 'M3 20h18M4 16l4-5 4 3 4-6M16 8l4-3M16 8v3M16 8h3',
  data: 'M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zm0 0v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3',
  strategies: 'M6 3v18M18 3v18M6 8h12M6 16h12M10 12h4',
  signals: 'M13 2L4 14h7l-1 8 9-12h-7z',
  library: 'M5 4h4v16H5zM10 4h4v16h-4zM15.5 5l3.9-1 3.6 15.5-3.9 1z',
  settings: 'M12 15a3 3 0 100-6 3 3 0 000 6zM19.4 15a1.7 1.7 0 00.3 1.8l.1.1a2 2 0 11-2.8 2.8l-.1-.1a1.7 1.7 0 00-1.8-.3 1.7 1.7 0 00-1 1.5V21a2 2 0 11-4 0v-.1a1.7 1.7 0 00-1.1-1.5 1.7 1.7 0 00-1.8.3l-.1.1a2 2 0 11-2.8-2.8l.1-.1a1.7 1.7 0 00.3-1.8 1.7 1.7 0 00-1.5-1H3a2 2 0 110-4h.1a1.7 1.7 0 001.5-1.1 1.7 1.7 0 00-.3-1.8l-.1-.1a2 2 0 112.8-2.8l.1.1a1.7 1.7 0 001.8.3H9a1.7 1.7 0 001-1.5V3a2 2 0 114 0v.1a1.7 1.7 0 001 1.5 1.7 1.7 0 001.8-.3l.1-.1a2 2 0 112.8 2.8l-.1.1a1.7 1.7 0 00-.3 1.8V9a1.7 1.7 0 001.5 1H21a2 2 0 110 4h-.1a1.7 1.7 0 00-1.5 1z',
  universe: 'M12 12m-2 0a2 2 0 104 0 2 2 0 10-4 0M5 6a2 2 0 104 0 2 2 0 10-4 0M15 18a2 2 0 104 0 2 2 0 10-4 0M15 5a2 2 0 104 0 2 2 0 10-4 0M5 18a2 2 0 104 0 2 2 0 10-4 0M8.6 7.4l2 3M13.7 13.3l2 3.4M13.6 10.6l2.3-4M8.4 16.6l2.3-3.4',
  assistant: 'M4 5h16v10H9l-4 4V5zM8 9h8M8 12h5',
  search: 'M11 18a7 7 0 100-14 7 7 0 000 14zM20 20l-4-4',
  workflow: 'M3 5h6v4H3zM15 15h6v4h-6zM15 5h6v4h-6zM9 7h6M18 9v6M6 9v8h9',
  chevron: 'M6 9l6 6 6-6',
  check: 'M5 12l5 5 9-10',
  collapse: 'M15 6l-6 6 6 6',
  sun: 'M12 16a4 4 0 100-8 4 4 0 000 8zM12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4',
  moon: 'M21 12.8A9 9 0 1111.2 3a7 7 0 009.8 9.8z',
};

export function Icon({ name }: { name: keyof typeof PATHS | string }) {
  return <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={PATHS[name]} /></svg>;
}
