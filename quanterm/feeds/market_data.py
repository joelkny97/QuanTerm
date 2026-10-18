"""Provider-backed daily research data, independent of web frameworks."""
from __future__ import annotations

from quanterm.core.calendar import session_close
from quanterm.core.instruments import exchanges, lookup
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable, Dict, Optional
from zoneinfo import ZoneInfo

from .api import YahooFinanceProvider
from .adjustments import prepare_rows
from .research import DailyBarFeed


class MarketDataProviderError(RuntimeError):
    """The upstream provider could not supply usable data."""


class YahooResearchData:
    """Bounded daily data fetches for US-equity research and live monitoring.

    The existing engine assumes US regular sessions. A 15-minute buffer follows
    its assumed close; this is not an exchange calendar or finality guarantee.
    """

    def __init__(self, provider: Optional[Any] = None, clock: Optional[Callable[[], datetime]] = None, *, provider_config: Optional[Dict[str, Any]] = None, source_name: str = "Yahoo Finance") -> None:
        self.provider = provider or YahooFinanceProvider()
        self.provider_config = provider_config or {"base_url": "https://query1.finance.yahoo.com", "events": "history|div|split", "include_adjusted_close": True}
        self.source_name = source_name
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def fetch(self, payload: Any, *, live: bool = False) -> Dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("expected a market data request object")
        instrument = lookup(payload.get("symbol", ""))
        symbol = instrument.symbol
        venue = exchanges()[instrument.exchange]
        interval = payload.get("interval", "1d")
        if interval not in ("1d", "1wk", "1mo", "1m", "5m", "15m", "30m", "60m", "1h", "90m") or (live and interval != "1d"):
            raise ValueError("unsupported interval; live monitoring uses daily bars")
        now = self.clock().astimezone(timezone.utc)
        zone = ZoneInfo(instrument.timezone)
        close = session_close(venue)
        buffered = (datetime.combine(date.min, close) + timedelta(minutes=15)).time() if close < time(23, 45) else close
        today = now.astimezone(zone).date()
        if live:
            start, end = today - timedelta(days=365), today
        else:
            try:
                start, end = date.fromisoformat(payload["start"]), date.fromisoformat(payload["end"])
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError("start and end must be YYYY-MM-DD dates") from exc
            if start > end or end > today or (end - start).days > 2800:
                raise ValueError("use an ordered date range ending no later than today, at most 2,800 calendar days")
        try:
            rows = list(self.provider.fetch_ohlcv(
                symbol=symbol, start=datetime.combine(start, time.min, timezone.utc),
                end=datetime.combine(end + timedelta(days=1), time.min, timezone.utc),
                timeframe=interval, config=self.provider_config,
                timeout=8, max_retries=0,
            ))
        except Exception as exc:
            raise MarketDataProviderError(f"{self.source_name} data request failed. Retry later or use a saved dataset.") from exc
        completed, latest = [], None
        excluded = 0
        try:
            seen = set()
            for row in sorted(rows, key=lambda row: row["timestamp"]):
                session = date.fromisoformat(row["timestamp"][:10])
                if not start <= session <= end:
                    continue
                if interval == "1d" and session in seen:
                    raise ValueError("duplicate daily session")
                seen.add(session)
                # Preserve event and adjusted-close fields for downstream validation.
                cutoff = datetime.combine(session, buffered, zone)
                complete = now >= cutoff if interval == "1d" else True
                latest = {"row": row, "complete": complete}
                if complete:
                    completed.append(row)
                else:
                    excluded += 1
            if not latest:
                raise ValueError("no daily bars returned for this symbol and range")
            if len(completed) > 2000:
                raise ValueError("range exceeds 2,000 bars; choose a shorter range")
        except (KeyError, TypeError, ValueError) as exc:
            raise MarketDataProviderError(str(exc)) from exc
        issue = None
        if interval != "1d":
            issue = "Saved for inspection/export. The backtester supports daily bars only."
        elif not completed:
            issue = "No completed daily bars yet. Extend the range or wait for the session to close."
        else:
            try:
                # Backtests adjust for splits and dividends, so readiness is judged on total-return rows.
                list(DailyBarFeed(prepare_rows(completed, symbol, "total_return"), symbol=symbol))
            except ValueError as exc:
                issue = str(exc)
        return {
            "symbol": symbol, "provider": self.source_name, "interval": interval,
            "start": start.isoformat(), "end": end.isoformat(),
            "fetched_at": now.isoformat(), "rows": completed,
            "bar_count": len(completed), "excluded_incomplete": excluded,
            "latest": latest, "backtest_ready": issue is None, "validation_error": issue,
            "assumptions": [
                f"{instrument.asset_class} on {venue['name']}, daily bars, {instrument.timezone}; provider data may be delayed",
                f"completed after the assumed {close.strftime('%H:%M')} local close plus a 15-minute buffer; holidays and early closes not modeled",
                "fetch time is not the last trade time; latest candle may be from a previous session",
                "splits and dividends are retained as provided; backtests choose total-return, split-adjusted or as-traded prices",
            ],
        }
