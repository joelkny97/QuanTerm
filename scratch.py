from quanterm.feeds import DataFeedConfigurator

manager = DataFeedConfigurator().build_data_manager("configs/data_sources.yaml")

dataset = manager.get_ohlcv(
    symbols="MSFT",
    start='2026-06-01',
    end='2026-06-21',
    timeframe="1w",
    source="alpha_vantage_history",
)

print(dataset.report)
