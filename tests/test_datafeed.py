import pytest
from quanterm.feeds.datafeed import FileDataFeed


@pytest.fixture
def csv_file(tmp_path):
    p = tmp_path / "test.csv"
    p.write_text("a,b\n1,2\n3,4\n")
    return p


@pytest.fixture
def jsonl_file(tmp_path):
    p = tmp_path / "test.jsonl"
    p.write_text('{"x": 1}\n{"x": 2}\n')
    return p


def test_csv_parsing(csv_file):
    feed = FileDataFeed(str(csv_file))
    rows = list(feed)
    assert rows == [{"a": "1", "b": "2"}, {"a": "3", "b": "4"}]


def test_jsonl_parsing(jsonl_file):
    feed = FileDataFeed(str(jsonl_file))
    rows = list(feed)
    # JSON numbers should be parsed into Python ints
    assert rows == [{"x": 1}, {"x": 2}]


def test_filedatafeed_iter_and_close(jsonl_file):
    feed = FileDataFeed(str(jsonl_file))
    it = iter(feed)
    first = next(it)
    assert isinstance(first, dict)
    # calling close should not raise
    feed.close()
