import pytest

from quanterm.feeds.datamanager import DataManager, StaticUniverseProvider


def test_get_ohlcv_from_file_normalizes_and_filters(tmp_path):
    prices = tmp_path / "prices.csv"
    prices.write_text(
        "symbol,timestamp,open,high,low,close,volume,available_time\n"
        "aapl,2024-01-02,100,110,99,105,1000,2024-01-03\n"
        "MSFT,2024-01-02,50,55,48,52,2000,2024-01-03\n"
        "AAPL,2024-01-04,106,112,104,111,1200,2024-01-05\n"
    )
    manager = DataManager.from_files({"csv": prices}, default_source="csv")

    dataset = manager.get_ohlcv(
        symbols=["AAPL"],
        start="2024-01-01",
        end="2024-01-03",
    )

    rows = dataset.to_records()
    assert len(rows) == 1
    assert rows[0]["symbol"] == "AAPL"
    assert rows[0]["close"] == 105.0
    assert dataset.report.passed


def test_load_csv_returns_canonical_market_dataset(tmp_path):
    prices = tmp_path / "prices.csv"
    prices.write_text(
        "symbol,timestamp,open,high,low,close,volume\n"
        "AAPL,2024-01-02,100,110,99,105,1000\n"
        "MSFT,2024-01-02,50,55,48,52,2000\n"
    )
    manager = DataManager()

    dataset = manager.load_csv(prices, symbols="AAPL")

    assert dataset.request.source == "csv"
    assert dataset.report.passed
    assert dataset.to_records()[0]["symbol"] == "AAPL"
    assert dataset.to_records()[0]["close"] == 105.0


def test_load_parquet_returns_canonical_market_dataset(tmp_path):
    pa = pytest.importorskip("pyarrow")
    pq = pytest.importorskip("pyarrow.parquet")

    prices = tmp_path / "prices.parquet"
    table = pa.table(
        {
            "symbol": ["AAPL", "MSFT"],
            "timestamp": ["2024-01-02", "2024-01-02"],
            "open": [100.0, 50.0],
            "high": [110.0, 55.0],
            "low": [99.0, 48.0],
            "close": [105.0, 52.0],
            "volume": [1000.0, 2000.0],
        }
    )
    pq.write_table(table, prices)
    manager = DataManager()

    dataset = manager.load_parquet(prices, symbols=["MSFT"])

    assert dataset.request.source == "parquet"
    assert dataset.report.passed
    assert dataset.to_records()[0]["symbol"] == "MSFT"
    assert dataset.to_records()[0]["close"] == 52.0


def test_get_ohlcv_filters_unavailable_rows_as_of(tmp_path):
    prices = tmp_path / "prices.csv"
    prices.write_text(
        "symbol,timestamp,open,high,low,close,volume,available_time\n"
        "AAPL,2024-01-02,100,110,99,105,1000,2024-01-03\n"
        "AAPL,2024-01-03,106,112,104,111,1200,2024-01-05\n"
    )
    manager = DataManager.from_files({"csv": prices}, default_source="csv")

    dataset = manager.get_ohlcv(symbols="AAPL", as_of="2024-01-04")

    assert [row["timestamp"].date().isoformat() for row in dataset] == ["2024-01-02"]


def test_get_ohlcv_reports_when_all_rows_are_filtered_out(tmp_path):
    prices = tmp_path / "prices.csv"
    prices.write_text(
        "symbol,timestamp,open,high,low,close,volume\n"
        "MSFT,2026-06-01,100,110,99,105,1000\n"
    )
    manager = DataManager.from_files({"csv": prices}, default_source="csv")

    dataset = manager.get_ohlcv(
        symbols="MSFT",
        start="2023-01-01",
        end="2025-12-31",
    )

    assert dataset.rows == ()
    assert dataset.report.passed
    assert [issue.code for issue in dataset.report.issues] == ["filtered_out"]


def test_get_ohlcv_reports_price_quality_issues(tmp_path):
    prices = tmp_path / "bad_prices.csv"
    prices.write_text(
        "symbol,timestamp,open,high,low,close,volume\n"
        "AAPL,2024-01-02,120,110,99,105,1000\n"
    )
    manager = DataManager.from_files({"csv": prices}, default_source="csv")

    dataset = manager.get_ohlcv(symbols="AAPL")

    assert not dataset.report.passed
    assert "price_above_high" in dataset.rows[0]["quality_flags"]
    assert [issue.code for issue in dataset.report.issues] == ["price_range"]


def test_static_universe_provider_is_point_in_time(tmp_path):
    prices = tmp_path / "prices.csv"
    prices.write_text(
        "symbol,timestamp,open,high,low,close,volume\n"
        "AAPL,2020-01-02,100,110,99,105,1000\n"
        "MSFT,2020-01-02,50,55,48,52,2000\n"
    )
    universe = StaticUniverseProvider(
        {
            "tech": [
                {"symbol": "AAPL", "start": "2010-01-01"},
                {"symbol": "MSFT", "start": "2021-01-01"},
            ]
        }
    )
    manager = DataManager.from_files({"csv": prices}, default_source="csv", universe_provider=universe)

    dataset = manager.get_ohlcv(universe="tech", as_of="2020-01-03")

    assert [row["symbol"] for row in dataset] == ["AAPL"]
