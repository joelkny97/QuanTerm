"use client";

import { useRouter, useSearchParams } from 'next/navigation';
import { type ReactNode, useCallback, useEffect, useState } from 'react';
import { api } from '../../lib/api';
import { errorMessage } from '../../lib/format';
import type { Overview } from '../../lib/markets';
import { TopNews } from '../news-page';
import { Watchlist } from '../watchlist';
import { CrossAsset, InstrumentChart, Movers, TickerStrip, WorldIndices } from './board';

const DEFAULT_SYMBOL = '^GSPC';

/** Markets home: the selected instrument is kept in `?symbol=` so commands and links can drive it. */
export function MarketsBoard({ children }: { children?: ReactNode }) {
  const router = useRouter();
  const params = useSearchParams();
  const selected = (params.get('symbol') || DEFAULT_SYMBOL).toUpperCase();
  const select = useCallback((symbol: string) => router.replace(`/?symbol=${encodeURIComponent(symbol)}`, { scroll: false }), [router]);
  const [indices, setIndices] = useState<Overview | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try { setIndices(await api<Overview>('v1/markets/overview?group=indices', { signal: controller.signal })); setError(''); }
      catch (error) { if (!controller.signal.aborted) setError(errorMessage(error, 'Index data unavailable.')); }
      if (!controller.signal.aborted) timer = setTimeout(load, 60_000);
    }
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, []);

  return <>
    <TickerStrip onSelect={select} />
    <TopNews />
    <div className="home-grid">
      <div className="span-5"><WorldIndices data={indices} error={error} selected={selected} onSelect={select} /></div>
      <div className="span-7"><InstrumentChart symbol={selected} /></div>
      <div className="span-5"><CrossAsset selected={selected} onSelect={select} /></div>
      <div className="span-7"><Watchlist onSelect={select} /></div>
      <div className="span-4"><Movers data={indices} onSelect={select} /></div>
      {children}
    </div>
  </>;
}
