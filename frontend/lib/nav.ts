/** Workspace navigation and command-bar parsing. Pure functions for unit testing. */

export interface NavItem { href: string; label: string; icon: string; match: string[]; keywords: string[] }

export const NAV: readonly NavItem[] = [
  { href: '/', label: 'Markets', icon: 'markets', match: ['/'], keywords: ['home', 'markets', 'watchlist'] },
  { href: '/research', label: 'Research', icon: 'research', match: ['/research'], keywords: ['research', 'signals', 'lab', 'stats', 'cointegration'] },
  { href: '/forecast', label: 'Forecast', icon: 'forecast', match: ['/forecast'], keywords: ['forecast', 'projection', 'monte carlo', 'stress', 'scenario', 'var'] },
  { href: '/backtest', label: 'Backtest', icon: 'backtest', match: ['/backtest'], keywords: ['backtest', 'lab', 'run'] },
  { href: '/signals', label: 'Signals', icon: 'signals', match: ['/signals'], keywords: ['signals', 'live', 'armed', 'alerts'] },
  { href: '/portfolio', label: 'Portfolio', icon: 'portfolio', match: ['/portfolio'], keywords: ['portfolio', 'paper', 'orders', 'book', 'balance sheet', 'net worth', 'assets', 'liabilities', 'debt', 'mortgage'] },
  { href: '/universe', label: 'Universe', icon: 'universe', match: ['/universe'], keywords: ['universe', 'graph', 'relationships', 'entity', 'company', 'insiders', 'directors', 'officers', 'holders', '13f', 'funds', 'managers', 'cusip', 'cik', 'lei'] },
  { href: '/assistant', label: 'Assistant', icon: 'assistant', match: ['/assistant'], keywords: ['assistant', 'chat', 'ask', 'ai', 'llm', 'copilot', 'question'] },
  { href: '/data/historical', label: 'Data', icon: 'data', match: ['/data'], keywords: ['data', 'history', 'live', 'options', 'ticks', 'stream', 'import', 'fred', 'crypto', 'connectors', 'bulk', 'download', 'index', 'sector', 'fundamentals', 'financials', 'earnings', 'events', 'filings', 'news', 'social', 'reddit', 'stocktwits'] },
  { href: '/strategies', label: 'Strategies', icon: 'strategies', match: ['/strategies'], keywords: ['strategies', 'strategy', 'builder', 'docs'] },
  { href: '/library', label: 'Library', icon: 'library', match: ['/library'], keywords: ['library', 'reports', 'datasets', 'objects'] },
  { href: '/settings', label: 'Settings', icon: 'settings', match: ['/settings'], keywords: ['settings', 'sources', 'config'] },
];

export const PORTFOLIO_TABS = [{ href: '/portfolio', label: 'Paper books' }, { href: '/portfolio/balance-sheet', label: 'Balance sheet' }] as const;

export function isActive(item: NavItem, path: string): boolean {
  return item.match.some(prefix => prefix === '/' ? path === '/' : path === prefix || path.startsWith(`${prefix}/`));
}

export interface Command { code: string; label: string; href: string }

/** Mirrors quanterm.core.instruments.validate_symbol: AAPL, ^GSPC, EURUSD=X, ES=F, BTC-USD, 000001.SS. */
export const SYMBOL_PATTERN = '\\^?[A-Za-z0-9][A-Za-z0-9.\\-]{0,19}(=[XFxf])?';
const SYMBOL = new RegExp(`^${SYMBOL_PATTERN}$`);
export const isSymbol = (value: string) => SYMBOL.test(value);

/** Fixed commands; symbol commands are built from the typed arguments. */
const PAGES: readonly Command[] = [
  { code: 'MKT', label: 'Markets overview', href: '/' },
  { code: 'RS', label: 'Research lab', href: '/research' },
  { code: 'FC', label: 'Forecast lab', href: '/forecast' },
  { code: 'BT', label: 'Backtest lab', href: '/backtest' },
  { code: 'PBT', label: 'Portfolio backtest', href: '/backtest/portfolio' },
  { code: 'SIG', label: 'Live strategy signals', href: '/signals' },
  { code: 'PORT', label: 'Paper portfolio', href: '/portfolio' },
  { code: 'NW', label: 'Balance sheet and net worth', href: '/portfolio/balance-sheet' },
  { code: 'HIST', label: 'Historical data', href: '/data/historical' },
  { code: 'LIVE', label: 'Live daily data', href: '/data/live' },
  { code: 'FA', label: 'Company fundamentals', href: '/data/fundamentals' },
  { code: 'EVT', label: 'Corporate events & earnings', href: '/data/events' },
  { code: 'NEWS', label: 'News & social', href: '/data/news' },
  { code: 'UNI', label: 'Universe: companies, people, funds and relationships', href: '/universe' },
  { code: 'ASK', label: 'Assistant: ask about anything', href: '/assistant' },
  { code: 'TICK', label: 'Live tick stream', href: '/data/stream' },
  { code: 'OPT', label: 'Options chains', href: '/data/options' },
  { code: 'IMPORT', label: 'Data connectors', href: '/data/connectors' },
  { code: 'STRAT', label: 'Strategy library', href: '/strategies' },
  { code: 'LIB', label: 'Books & reports', href: '/library' },
  { code: 'SET', label: 'Settings & sources', href: '/settings' },
  { code: 'USERS', label: 'Users & roles (admin)', href: '/settings/users' },
  { code: 'ME', label: 'Your account', href: '/account' },
];

const WITH_SYMBOL: Record<string, (symbol: string) => Command> = {
  BT: symbol => ({ code: `BT ${symbol}`, label: `Backtest ${symbol}`, href: `/backtest?symbol=${encodeURIComponent(symbol)}` }),
  HIST: symbol => ({ code: `HIST ${symbol}`, label: `${symbol} price history`, href: `/data/historical?symbol=${encodeURIComponent(symbol)}` }),
  LIVE: symbol => ({ code: `LIVE ${symbol}`, label: `${symbol} live daily candle`, href: `/data/live?symbol=${encodeURIComponent(symbol)}` }),
  FA: symbol => ({ code: `FA ${symbol}`, label: `${symbol} fundamentals`, href: `/data/fundamentals?symbol=${encodeURIComponent(symbol)}` }),
  NEWS: symbol => ({ code: `NEWS ${symbol}`, label: `${symbol} news & social`, href: `/data/news?symbol=${encodeURIComponent(symbol)}` }),
  UNI: symbol => ({ code: `UNI ${symbol}`, label: `${symbol} in the universe`, href: `/universe?q=${encodeURIComponent(symbol)}` }),
  ASK: symbol => ({ code: `ASK ${symbol}`, label: `Ask about ${symbol}`, href: `/assistant?symbol=${encodeURIComponent(symbol)}` }),
  GRAPH: symbol => ({ code: `GRAPH ${symbol}`, label: `${symbol} relationship graph`, href: `/universe?q=${encodeURIComponent(symbol)}` }),
  EVT: symbol => ({ code: `EVT ${symbol}`, label: `${symbol} events & earnings`, href: `/data/events?symbol=${encodeURIComponent(symbol)}` }),
  OPT: symbol => ({ code: `OPT ${symbol}`, label: `${symbol} options chain`, href: `/data/options?symbol=${encodeURIComponent(symbol)}` }),
};

/** Suggestions for the typed text, best match first. */
export function suggest(input: string, limit = 7): Command[] {
  const text = input.trim().toUpperCase().replace(/\s*<GO>$/, '');
  if (!text) return PAGES.slice(0, limit);
  const [head, ...rest] = text.split(/\s+/);
  const out: Command[] = [];
  if (rest.length === 1 && WITH_SYMBOL[head] && SYMBOL.test(rest[0])) out.push(WITH_SYMBOL[head](rest[0]));
  if (head === 'RS' && rest.length >= 1 && rest.length <= 8 && rest.every(value => SYMBOL.test(value))) {
    out.push({ code: `RS ${rest.join(' ')}`, label: `Research ${rest.join(', ')}`, href: `/research?symbols=${rest.map(encodeURIComponent).join(',')}` });
  }
  if (!rest.length) {
    out.push(...PAGES.filter(item => item.code.startsWith(head)));
    const lower = text.toLowerCase();
    for (const item of NAV) {
      if (item.keywords.some(word => word.startsWith(lower)) && !out.some(command => command.href === item.href)) {
        out.push({ code: item.label.toUpperCase(), label: item.label, href: item.href });
      }
    }
    if (SYMBOL.test(head) && !PAGES.some(item => item.code === head)) out.push({ code: `${head} <GO>`, label: `${head} overview`, href: `/?symbol=${encodeURIComponent(head)}` }, WITH_SYMBOL.HIST(head), WITH_SYMBOL.BT(head));
  }
  return out.slice(0, limit);
}
