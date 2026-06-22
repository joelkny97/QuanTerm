import io
import json
import pytest

from quanterm.feeds import (
    ApiProviderRegistry,
    DataManager,
    DatabaseDataFeed,
    FileDataFeed,
)
from quanterm.feeds.config import DataFeedConfigurator, FeedBuildContext, FeedFactory
from quanterm.feeds.datafeed import DataFeed


class FakeResponse(io.StringIO):
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()


def fake_urlopen(request, timeout=20):
    assert request.full_url == "https://example.test/prices?asset_class=equity"
    assert request.get_method() == "GET"
    payload = {
        "data": {
            "bars": [
                {
                    "ticker": "aapl",
                    "date": "2024-01-02",
                    "o": 100,
                    "h": 110,
                    "l": 99,
                    "c": 105,
                    "v": 1000,
                },
                {
                    "ticker": "MSFT",
                    "date": "2024-01-02",
                    "o": 50,
                    "h": 55,
                    "l": 48,
                    "c": 52,
                    "v": 2000,
                },
            ]
        }
    }
    return FakeResponse(json.dumps(payload))


def fake_yahoo_urlopen(request, timeout=20):
    assert request.full_url == "https://query1.finance.yahoo.com/v7/finance/quote?symbols=AAPL%2CMSFT"
    assert request.get_header("User-agent")
    payload = {
        "quoteResponse": {
            "result": [
                {
                    "symbol": "AAPL",
                    "regularMarketTime": 1704214800,
                    "regularMarketOpen": 185.0,
                    "regularMarketDayHigh": 190.0,
                    "regularMarketDayLow": 184.0,
                    "regularMarketPrice": 188.5,
                    "regularMarketVolume": 1000000,
                },
                {
                    "symbol": "MSFT",
                    "regularMarketTime": 1704214800,
                    "regularMarketOpen": 370.0,
                    "regularMarketDayHigh": 375.0,
                    "regularMarketDayLow": 369.0,
                    "regularMarketPrice": 372.25,
                    "regularMarketVolume": 2000000,
                },
            ]
        }
    }
    return FakeResponse(json.dumps(payload))


def fake_yahoo_history_urlopen(request, timeout=20):
    symbol = request.full_url.split("/chart/", 1)[1].split("?", 1)[0]
    assert symbol in ("ORCL", "MSFT")
    assert "period1=1672531200" in request.full_url
    assert "period2=1767139200" in request.full_url
    assert "interval=1d" in request.full_url
    payload = {
        "chart": {
            "result": [
                {
                    "timestamp": [1672765800, 1672852200],
                    "indicators": {
                        "quote": [
                            {
                                "open": [82.47, 83.19],
                                "high": [83.89, 84.1],
                                "low": [82.16, 82.2],
                                "close": [83.72, 83.0],
                                "volume": [7200000, 6500000],
                            }
                        ],
                        "adjclose": [{"adjclose": [81.5, 80.8]}],
                    },
                }
            ],
            "error": None,
        }
    }
    return FakeResponse(json.dumps(payload))


def fake_yahoo_options_urlopen(request, timeout=20):
    assert request.full_url == "https://query1.finance.yahoo.com/v7/finance/options/AAPL?date=1782086400"
    payload = {
        "optionChain": {
            "result": [
                {
                    "underlyingSymbol": "AAPL",
                    "expirationDates": [1782086400],
                    "options": [
                        {
                            "expirationDate": 1782086400,
                            "calls": [
                                {
                                    "contractSymbol": "AAPL260622C00100000",
                                    "strike": 100.0,
                                    "bid": 12.3,
                                    "ask": 12.5,
                                }
                            ],
                            "puts": [
                                {
                                    "contractSymbol": "AAPL260622P00100000",
                                    "strike": 100.0,
                                    "bid": 2.3,
                                    "ask": 2.5,
                                }
                            ],
                        }
                    ],
                }
            ],
            "error": None,
        }
    }
    return FakeResponse(json.dumps(payload))


def fake_yahoo_options_auth_urlopen(request, timeout=20):
    assert request.full_url == (
        "https://query1.finance.yahoo.com/v7/finance/options/AAPL?"
        "formatted=true&straddle=false&lang=en-US&region=US&date=1782086400&crumb=crumb-token"
    )
    assert request.get_header("Cookie") == "A1=session-token"
    return FakeResponse(
        json.dumps(
            {
                "optionChain": {
                    "result": [
                        {
                            "options": [
                                {
                                    "expirationDate": 1782086400,
                                    "calls": [{"contractSymbol": "AAPL260622C00100000", "strike": 100.0}],
                                    "puts": [],
                                }
                            ]
                        }
                    ],
                    "error": None,
                }
            }
        )
    )


def fake_alpha_vantage_quote_urlopen(request, timeout=20):
    assert request.full_url == (
        "https://www.alphavantage.co/query?function=GLOBAL_QUOTE&symbol=IBM&datatype=json&apikey=demo"
    )
    payload = {
        "Global Quote": {
            "01. symbol": "IBM",
            "02. open": "181.00",
            "03. high": "183.00",
            "04. low": "180.00",
            "05. price": "182.50",
            "06. volume": "123456",
            "07. latest trading day": "2024-01-02",
        }
    }
    return FakeResponse(json.dumps(payload))


def fake_alpha_vantage_quote_csv_urlopen(request, timeout=20):
    assert request.full_url == (
        "https://www.alphavantage.co/query?function=GLOBAL_QUOTE&symbol=IBM&datatype=csv&apikey=demo&entitlement=delayed"
    )
    return FakeResponse(
        "symbol,open,high,low,price,volume,latest trading day\n"
        "IBM,181.00,183.00,180.00,182.50,123456,2024-01-02\n"
    )


def fake_alpha_vantage_history_urlopen(request, timeout=20):
    assert request.full_url == (
        "https://www.alphavantage.co/query?function=TIME_SERIES_DAILY&symbol=IBM&outputsize=compact&datatype=json&apikey=demo"
    )
    payload = {
        "Time Series (Daily)": {
            "2024-01-04": {
                "1. open": "191.00",
                "2. high": "193.00",
                "3. low": "190.00",
                "4. close": "192.50",
                "5. volume": "654321",
            },
            "2024-01-02": {
                "1. open": "181.00",
                "2. high": "183.00",
                "3. low": "180.00",
                "4. close": "182.50",
                "5. volume": "123456",
            }
        }
    }
    return FakeResponse(json.dumps(payload))


def fake_alpha_vantage_weekly_history_urlopen(request, timeout=20):
    assert request.full_url == (
        "https://www.alphavantage.co/query?function=TIME_SERIES_WEEKLY&symbol=IBM&datatype=json&apikey=demo"
    )
    payload = {
        "Weekly Time Series": {
            "2024-01-05": {
                "1. open": "181.00",
                "2. high": "183.00",
                "3. low": "180.00",
                "4. close": "182.50",
                "5. volume": "123456",
            }
        }
    }
    return FakeResponse(json.dumps(payload))


def fake_alpha_vantage_monthly_history_urlopen(request, timeout=20):
    assert request.full_url == (
        "https://www.alphavantage.co/query?function=TIME_SERIES_MONTHLY&symbol=IBM&datatype=json&apikey=demo"
    )
    payload = {
        "Monthly Time Series": {
            "2024-01-31": {
                "1. open": "181.00",
                "2. high": "183.00",
                "3. low": "180.00",
                "4. close": "182.50",
                "5. volume": "123456",
            }
        }
    }
    return FakeResponse(json.dumps(payload))


def fake_alpha_vantage_information_urlopen(request, timeout=20):
    return FakeResponse(json.dumps({"Information": "This endpoint requires a premium API key."}))


def fake_alpha_vantage_empty_payload_urlopen(request, timeout=20):
    return FakeResponse(json.dumps({"Meta Data": {"1. Information": "Daily Prices"}}))


def test_yaml_config_builds_api_data_feed(tmp_path):
    config_path = tmp_path / "feeds.yaml"
    config_path.write_text(
        """
default_source: vendor_prices
sources:
  vendor_prices:
    type: api
    mode: snapshot
    request:
      url: https://example.test/prices
      params:
        asset_class: equity
    response:
      records_path: data.bars
"""
    )

    manager = DataFeedConfigurator().build_data_manager(config_path, urlopen=fake_urlopen)

    assert manager.list_sources() == ("vendor_prices",)
    assert len(list(manager._resolve_feed("vendor_prices"))) == 2


def test_configured_api_feed_converter_supports_direct_data_manager_reads(tmp_path):
    config_path = tmp_path / "feeds.yaml"
    config_path.write_text(
        """
default_source: vendor_prices
sources:
  vendor_prices:
    type: api
    mode: snapshot
    request:
      url: https://example.test/prices
      params:
        asset_class: equity
    response:
      records_path: data.bars
    converter:
      type: field_map
      fields:
        symbol: ticker
        timestamp: date
        open: o
        high: h
        low: l
        close: c
        volume: v
"""
    )
    manager = DataFeedConfigurator().build_data_manager(config_path, urlopen=fake_urlopen)

    dataset = manager.get_ohlcv(symbols="AAPL")

    assert dataset.report.passed
    assert dataset.rows[0]["symbol"] == "AAPL"
    assert dataset.rows[0]["close"] == 105.0


def test_api_feed_can_be_materialized_into_file_data_feed(tmp_path):
    config_path = tmp_path / "feeds.yaml"
    output_path = tmp_path / "vendor_prices.csv"
    config_path.write_text(
        """
type: api
mode: snapshot
request:
  url: https://example.test/prices
  params:
    asset_class: equity
response:
  records_path: data.bars
converter:
  type: field_map
  fields:
    symbol: ticker
    timestamp: date
    open: o
    high: h
    low: l
    close: c
    volume: v
materialize:
  format: csv
"""
    )
    configurator = DataFeedConfigurator()
    source_config = configurator.load_config(config_path)

    file_feed = configurator.materialize_source(source_config, output_path, urlopen=fake_urlopen)
    manager = DataManager(feeds={"local": file_feed}, default_source="local")
    dataset = manager.get_ohlcv(symbols="AAPL")

    assert isinstance(file_feed, FileDataFeed)
    assert output_path.exists()
    assert dataset.report.passed
    assert dataset.rows[0]["symbol"] == "AAPL"
    assert dataset.rows[0]["close"] == 105.0


def test_api_feed_can_be_materialized_into_database_data_feed(tmp_path):
    config_path = tmp_path / "feeds.yaml"
    output_path = tmp_path / "vendor_prices.sqlite"
    config_path.write_text(
        """
type: api
mode: snapshot
request:
  url: https://example.test/prices
  params:
    asset_class: equity
response:
  records_path: data.bars
converter:
  type: field_map
  fields:
    symbol: ticker
    timestamp: date
    open: o
    high: h
    low: l
    close: c
    volume: v
materialize:
  format: sqlite
  table: ohlcv
"""
    )
    configurator = DataFeedConfigurator()
    source_config = configurator.load_config(config_path)

    db_feed = configurator.materialize_source(source_config, output_path, urlopen=fake_urlopen)
    manager = DataManager(feeds={"sqlite": db_feed}, default_source="sqlite")
    dataset = manager.get_ohlcv(symbols="MSFT")

    assert isinstance(db_feed, DatabaseDataFeed)
    assert output_path.exists()
    assert dataset.report.passed
    assert dataset.rows[0]["symbol"] == "MSFT"
    assert dataset.rows[0]["close"] == 52.0


def test_quote_api_config_supports_direct_data_manager_reads(tmp_path):
    config_path = tmp_path / "feeds.yaml"
    config_path.write_text(
        """
default_source: market_quotes
providers:
  yahoo_finance:
    base_url: https://query1.finance.yahoo.com
sources:
  market_quotes:
    type: api_quote
    provider: yahoo_finance
    symbols: AAPL,MSFT
    mode: snapshot
    converter:
      type: yahoo_quote_ohlcv
"""
    )

    manager = DataFeedConfigurator().build_data_manager(config_path, urlopen=fake_yahoo_urlopen)
    dataset = manager.get_ohlcv(symbols="AAPL")

    assert dataset.report.passed
    assert dataset.rows[0]["symbol"] == "AAPL"
    assert dataset.rows[0]["open"] == 185.0
    assert dataset.rows[0]["close"] == 188.5
    assert dataset.rows[0]["volume"] == 1000000.0


def test_quote_api_config_uses_registered_provider_strategy(tmp_path):
    class ExampleQuoteProvider:
        name = "example_quotes"
        display_name = "Example Quotes"

        def fetch_quotes(self, symbols, **kwargs):
            for symbol in symbols:
                yield {
                    "ticker": symbol,
                    "date": "2024-01-02",
                    "o": 10,
                    "h": 12,
                    "l": 9,
                    "c": 11,
                    "v": 100,
                }

        async def fetch_quotes_async(self, symbols):
            for symbol in symbols:
                yield {"ticker": symbol}

    config_path = tmp_path / "feeds.yaml"
    config_path.write_text(
        """
default_source: custom_quotes
sources:
  custom_quotes:
    type: api_quote
    provider: example_quotes
    symbols: TEST
    mode: snapshot
    converter:
      type: field_map
      fields:
        symbol: ticker
        timestamp: date
        open: o
        high: h
        low: l
        close: c
        volume: v
"""
    )

    registry = ApiProviderRegistry([ExampleQuoteProvider()])
    manager = DataFeedConfigurator(api_provider_registry=registry).build_data_manager(config_path)
    dataset = manager.get_ohlcv(symbols="TEST")

    assert dataset.report.passed
    assert dataset.rows[0]["symbol"] == "TEST"
    assert dataset.rows[0]["close"] == 11.0


def test_alpha_vantage_quote_provider_from_config(tmp_path):
    config_path = tmp_path / "feeds.yaml"
    config_path.write_text(
        """
default_source: alpha_quotes
sources:
  alpha_quotes:
    type: api_quote
    provider: alpha_vantage
    base_url: https://www.alphavantage.co/query
    api_key: demo
    symbols: IBM
    mode: snapshot
    converter:
      type: field_map
      fields:
        symbol: symbol
        timestamp: latest trading day
        open: open
        high: high
        low: low
        close: price
        volume: volume
"""
    )

    manager = DataFeedConfigurator().build_data_manager(config_path, urlopen=fake_alpha_vantage_quote_urlopen)
    dataset = manager.get_ohlcv(symbols="IBM")

    assert dataset.report.passed
    assert len(dataset.rows) == 1
    assert dataset.rows[0]["symbol"] == "IBM"
    assert dataset.rows[0]["close"] == 182.5


def test_alpha_vantage_quote_provider_supports_csv_and_entitlement(tmp_path):
    config_path = tmp_path / "feeds.yaml"
    config_path.write_text(
        """
default_source: alpha_quotes
sources:
  alpha_quotes:
    type: api_quote
    provider: alpha_vantage
    base_url: https://www.alphavantage.co/query
    api_key: demo
    symbols: IBM
    datatype: csv
    entitlement: delayed
    mode: snapshot
    converter:
      type: field_map
      fields:
        symbol: symbol
        timestamp: latest trading day
        open: open
        high: high
        low: low
        close: price
        volume: volume
"""
    )

    manager = DataFeedConfigurator().build_data_manager(config_path, urlopen=fake_alpha_vantage_quote_csv_urlopen)
    dataset = manager.get_ohlcv(symbols="IBM")

    assert dataset.report.passed
    assert dataset.rows[0]["symbol"] == "IBM"
    assert dataset.rows[0]["close"] == 182.5


def test_quote_api_config_can_materialize_to_database_feed(tmp_path):
    config_path = tmp_path / "quote.yaml"
    output_path = tmp_path / "quotes.sqlite"
    config_path.write_text(
        """
type: api_quote
provider: yahoo_finance
base_url: https://query1.finance.yahoo.com
symbols: AAPL,MSFT
mode: snapshot
converter:
  type: yahoo_quote_ohlcv
materialize:
  format: sqlite
  table: quotes
"""
    )
    configurator = DataFeedConfigurator()
    source_config = configurator.load_config(config_path)

    db_feed = configurator.materialize_source(source_config, output_path, urlopen=fake_yahoo_urlopen)
    manager = DataManager(feeds={"yahoo": db_feed}, default_source="yahoo")
    dataset = manager.get_ohlcv(symbols="MSFT")

    assert isinstance(db_feed, DatabaseDataFeed)
    assert dataset.report.passed
    assert dataset.rows[0]["symbol"] == "MSFT"
    assert dataset.rows[0]["close"] == 372.25


def test_history_api_config_supports_direct_data_manager_reads(tmp_path):
    config_path = tmp_path / "orcl_history.yaml"
    config_path.write_text(
        """
default_source: market_history
providers:
  yahoo_finance:
    base_url: https://query1.finance.yahoo.com
sources:
  market_history:
    type: api_history
    provider: yahoo_finance
    interval: 1d
    mode: snapshot
"""
    )

    manager = DataFeedConfigurator().build_data_manager(config_path, urlopen=fake_yahoo_history_urlopen)
    dataset = manager.get_ohlcv(
        symbols="ORCL",
        start="2023-01-01",
        end="2025-12-31",
        source="market_history",
    )

    assert dataset.report.passed
    assert len(dataset.rows) == 2
    assert dataset.rows[0]["symbol"] == "ORCL"
    assert dataset.rows[0]["close"] == 83.72
    assert dataset.rows[0]["adjusted_close"] == 81.5


def test_history_api_config_can_materialize_to_csv_feed(tmp_path):
    config_path = tmp_path / "orcl_history.yaml"
    output_path = tmp_path / "orcl_history.csv"
    config_path.write_text(
        """
type: api_history
provider: yahoo_finance
base_url: https://query1.finance.yahoo.com
interval: 1d
mode: snapshot
request:
  symbols: ORCL
  start: 2023-01-01
  end: 2025-12-31
  timeframe: 1d
materialize:
  format: csv
"""
    )
    configurator = DataFeedConfigurator()
    source_config = configurator.load_config(config_path)

    file_feed = configurator.materialize_source(source_config, output_path, urlopen=fake_yahoo_history_urlopen)
    manager = DataManager(feeds={"orcl_csv": file_feed}, default_source="orcl_csv")
    dataset = manager.get_ohlcv(symbols="ORCL")

    assert isinstance(file_feed, FileDataFeed)
    assert output_path.exists()
    assert dataset.report.passed
    assert len(dataset.rows) == 2


def test_history_api_source_can_fetch_any_requested_symbol(tmp_path):
    config_path = tmp_path / "history_source.yaml"
    config_path.write_text(
        """
default_source: market_history
providers:
  yahoo_finance:
    base_url: https://query1.finance.yahoo.com
sources:
  market_history:
    type: api_history
    provider: yahoo_finance
    interval: 1d
    mode: snapshot
"""
    )

    manager = DataFeedConfigurator().build_data_manager(config_path, urlopen=fake_yahoo_history_urlopen)
    dataset = manager.get_ohlcv(
        symbols="MSFT",
        start="2023-01-01",
        end="2025-12-31",
        source="market_history",
    )

    assert dataset.report.passed
    assert len(dataset.rows) == 2
    assert all(row["symbol"] == "MSFT" for row in dataset.rows)


def test_history_api_config_uses_registered_provider_strategy(tmp_path):
    class ExampleHistoryProvider:
        name = "example_history"
        display_name = "Example History"

        def fetch_ohlcv(self, symbol, start, end, timeframe, config, **kwargs):
            yield {
                "symbol": symbol,
                "timestamp": "2024-01-02T00:00:00+00:00",
                "open": 20,
                "high": 22,
                "low": 19,
                "close": 21,
                "volume": 200,
                "available_time": "2024-01-02T00:00:00+00:00",
            }

    config_path = tmp_path / "history_source.yaml"
    config_path.write_text(
        """
default_source: market_history
sources:
  market_history:
    type: api_history
    provider: example_history
    interval: 1d
    mode: snapshot
"""
    )

    registry = ApiProviderRegistry([ExampleHistoryProvider()])
    manager = DataFeedConfigurator(api_provider_registry=registry).build_data_manager(config_path)
    dataset = manager.get_ohlcv(
        symbols="ALT",
        start="2024-01-01",
        end="2024-01-03",
        source="market_history",
    )

    assert dataset.report.passed
    assert dataset.rows[0]["symbol"] == "ALT"
    assert dataset.rows[0]["close"] == 21.0


def test_options_api_config_uses_registered_provider_strategy(tmp_path):
    class ExampleOptionsProvider:
        name = "example_options"
        display_name = "Example Options"

        def fetch_options(self, symbols, config, **kwargs):
            yield {
                "symbol": symbols[0],
                "expiration": config["expiration"],
                "option_type": config["option_type"],
                "strike": 100,
                "bid": 1.2,
                "ask": 1.3,
            }

    config_path = tmp_path / "options_source.yaml"
    config_path.write_text(
        """
default_source: options_chain
sources:
  options_chain:
    type: api_options
    provider: example_options
    symbols: MSFT
    expiration: "2026-01-16"
    option_type: call
    mode: snapshot
"""
    )

    registry = ApiProviderRegistry([ExampleOptionsProvider()])
    feed = DataFeedConfigurator(api_provider_registry=registry).build_feed(
        DataFeedConfigurator().load_config(config_path)["sources"]["options_chain"]
    )
    rows = list(feed)

    assert rows[0]["symbol"] == "MSFT"
    assert rows[0]["expiration"] == "2026-01-16"
    assert rows[0]["option_type"] == "call"


def test_yahoo_options_api_config_fetches_chain_for_expiration(tmp_path):
    config_path = tmp_path / "options_source.yaml"
    config_path.write_text(
        """
default_source: yahoo_options
providers:
  yahoo_finance:
    base_url: https://query1.finance.yahoo.com
sources:
  yahoo_options:
    type: api_options
    provider: yahoo_finance
    symbols: AAPL
    expiration: "2026-06-22"
    mode: snapshot
"""
    )

    feed = DataFeedConfigurator().build_data_manager(config_path, urlopen=fake_yahoo_options_urlopen)._resolve_feed("yahoo_options")
    rows = list(feed)

    assert len(rows) == 2
    assert rows[0]["underlying_symbol"] == "AAPL"
    assert rows[0]["option_type"] == "call"
    assert rows[0]["expiration"] == 1782086400
    assert rows[1]["option_type"] == "put"


def test_yahoo_options_api_config_accepts_legacy_epoch_date(tmp_path):
    config_path = tmp_path / "options_source.yaml"
    config_path.write_text(
        """
default_source: yahoo_options
providers:
  yahoo_finance:
    base_url: https://query1.finance.yahoo.com
sources:
  yahoo_options:
    type: api_options
    provider: yahoo_finance
    symbols: AAPL
    date: 1782086400
    mode: snapshot
"""
    )

    feed = DataFeedConfigurator().build_data_manager(config_path, urlopen=fake_yahoo_options_urlopen)._resolve_feed("yahoo_options")

    assert list(feed)[0]["option_type"] == "call"


def test_yahoo_options_api_config_sends_cookie_and_crumb(tmp_path):
    config_path = tmp_path / "options_source.yaml"
    config_path.write_text(
        """
default_source: yahoo_options
providers:
  yahoo_finance:
    base_url: https://query1.finance.yahoo.com
    auth:
      type: static_cookie_crumb
      cookie: A1=session-token
      crumb: crumb-token
    options_params:
      formatted: true
      straddle: false
      lang: en-US
      region: US
sources:
  yahoo_options:
    type: api_options
    provider: yahoo_finance
    symbols: AAPL
    expiration: "2026-06-22"
    mode: snapshot
"""
    )

    feed = DataFeedConfigurator().build_data_manager(config_path, urlopen=fake_yahoo_options_auth_urlopen)._resolve_feed("yahoo_options")

    assert list(feed)[0]["contractSymbol"] == "AAPL260622C00100000"


def test_alpha_vantage_history_provider_from_config(tmp_path):
    config_path = tmp_path / "history_source.yaml"
    config_path.write_text(
        """
default_source: alpha_history
sources:
  alpha_history:
    type: api_history
    provider: alpha_vantage
    base_url: https://www.alphavantage.co/query
    api_key: demo
    interval: 1d
    mode: snapshot
"""
    )

    manager = DataFeedConfigurator().build_data_manager(config_path, urlopen=fake_alpha_vantage_history_urlopen)
    dataset = manager.get_ohlcv(
        symbols="IBM",
        start="2024-01-01",
        end="2024-01-03",
        source="alpha_history",
    )

    assert dataset.report.passed
    assert dataset.rows[0]["symbol"] == "IBM"
    assert dataset.rows[0]["close"] == 182.5


def test_alpha_vantage_history_provider_selects_weekly_function_from_timeframe(tmp_path):
    config_path = tmp_path / "history_source.yaml"
    config_path.write_text(
        """
default_source: alpha_history
sources:
  alpha_history:
    type: api_history
    provider: alpha_vantage
    base_url: https://www.alphavantage.co/query
    api_key: demo
    interval: 1d
    mode: snapshot
"""
    )

    manager = DataFeedConfigurator().build_data_manager(config_path, urlopen=fake_alpha_vantage_weekly_history_urlopen)
    dataset = manager.get_ohlcv(
        symbols="IBM",
        start="2024-01-01",
        end="2024-02-01",
        timeframe="1wk",
        source="alpha_history",
    )

    assert dataset.report.passed
    assert dataset.rows[0]["timestamp"].isoformat() == "2024-01-05T00:00:00"
    assert dataset.rows[0]["close"] == 182.5


def test_alpha_vantage_history_provider_selects_monthly_function_from_timeframe(tmp_path):
    config_path = tmp_path / "history_source.yaml"
    config_path.write_text(
        """
default_source: alpha_history
sources:
  alpha_history:
    type: api_history
    provider: alpha_vantage
    base_url: https://www.alphavantage.co/query
    api_key: demo
    interval: 1d
    mode: snapshot
"""
    )

    manager = DataFeedConfigurator().build_data_manager(config_path, urlopen=fake_alpha_vantage_monthly_history_urlopen)
    dataset = manager.get_ohlcv(
        symbols="IBM",
        start="2024-01-01",
        end="2024-02-01",
        timeframe="1mo",
        source="alpha_history",
    )

    assert dataset.report.passed
    assert dataset.rows[0]["timestamp"].isoformat() == "2024-01-31T00:00:00"
    assert dataset.rows[0]["close"] == 182.5


def test_alpha_vantage_history_provider_surfaces_information_payload(tmp_path):
    config_path = tmp_path / "history_source.yaml"
    config_path.write_text(
        """
default_source: alpha_history
sources:
  alpha_history:
    type: api_history
    provider: alpha_vantage
    base_url: https://www.alphavantage.co/query
    api_key: demo
    interval: 1d
    mode: snapshot
"""
    )

    manager = DataFeedConfigurator().build_data_manager(config_path, urlopen=fake_alpha_vantage_information_urlopen)
    with pytest.raises(RuntimeError, match="Alpha Vantage information"):
        manager.get_ohlcv(
            symbols="IBM",
            start="2024-01-01",
            end="2024-02-01",
            source="alpha_history",
        )


def test_alpha_vantage_history_provider_rejects_unknown_payload(tmp_path):
    config_path = tmp_path / "history_source.yaml"
    config_path.write_text(
        """
default_source: alpha_history
sources:
  alpha_history:
    type: api_history
    provider: alpha_vantage
    base_url: https://www.alphavantage.co/query
    api_key: demo
    interval: 1d
    mode: snapshot
"""
    )

    manager = DataFeedConfigurator().build_data_manager(config_path, urlopen=fake_alpha_vantage_empty_payload_urlopen)
    with pytest.raises(RuntimeError, match="did not include a recognized time series"):
        manager.get_ohlcv(
            symbols="IBM",
            start="2024-01-01",
            end="2024-02-01",
            source="alpha_history",
        )


def test_feed_factory_can_register_custom_source_builder():
    class MemoryFeed(DataFeed):
        def __init__(self, rows):
            self.rows = rows

        def __iter__(self):
            return iter(self.rows)

    class MemoryFeedBuilder:
        source_type = "memory"

        def build(self, config, context: FeedBuildContext):
            return MemoryFeed(config["rows"])

    factory = FeedFactory()
    factory.register(MemoryFeedBuilder())
    configurator = DataFeedConfigurator(feed_factory=factory)

    feed = configurator.build_feed(
        {
            "type": "memory",
            "rows": [{"symbol": "AAPL", "timestamp": "2024-01-02", "open": 1, "high": 2, "low": 1, "close": 2, "volume": 10}],
        }
    )

    assert list(feed)[0]["symbol"] == "AAPL"


def test_websocket_api_config_builds_async_feed(tmp_path):
    config_path = tmp_path / "stream.yaml"
    config_path.write_text(
        """
default_source: market_stream
sources:
  market_stream:
    type: api_websocket
    provider: yahoo_finance
    url: wss://streamer.finance.yahoo.com/?version=2
    symbols: ORCL
    max_messages: 1
    decoder:
      type: yahoo_pricing
"""
    )

    class FakeWebSocket:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def send(self, message):
            self.message = message

        async def recv(self):
            return '{"type":"pricing","message":"CgRNU0ZUFT3qx0MY0Ljvz9ZnKgNOTVMwCDgERV4hHz9lgBQeQNgBBA=="}'

    def fake_connect(url, headers):
        assert url == "wss://streamer.finance.yahoo.com/?version=2"
        return FakeWebSocket()

    manager = DataFeedConfigurator().build_data_manager(config_path, websocket_connect=fake_connect)
    feed = manager._resolve_feed("market_stream")

    rows = []

    async def run():
        async for row in feed:
            rows.append(row)

    import asyncio

    asyncio.get_event_loop().run_until_complete(run())
    assert rows[0]["symbol"] == "MSFT"
    assert rows[0]["price"] == 399.8299865722656


def test_websocket_api_config_requires_url():
    with pytest.raises(ValueError, match="requires url"):
        DataFeedConfigurator().build_feed(
            {
                "type": "api_websocket",
                "provider": "yahoo_finance",
                "symbols": "ORCL",
            }
        )
