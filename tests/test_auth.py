import io
from urllib.error import HTTPError

from quanterm.feeds.auth import StaticCookieCrumbAuthStrategy, YahooSessionAuthStrategy


class BytesResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()


class FakeYahooOpener:
    def __init__(self):
        self.urls = []

    def open(self, request, timeout=20):
        self.urls.append(request.full_url)
        if request.full_url == "https://query2.finance.yahoo.com/v1/test/getcrumb":
            return BytesResponse(b"crumb-token")
        return BytesResponse(b"")


class Seed404YahooOpener(FakeYahooOpener):
    def open(self, request, timeout=20):
        self.urls.append(request.full_url)
        if request.full_url == "https://finance.yahoo.com/quote/AAPL/":
            raise HTTPError(request.full_url, 404, "Not Found", {}, None)
        if request.full_url == "https://query2.finance.yahoo.com/v1/test/getcrumb":
            return BytesResponse(b"crumb-token")
        return BytesResponse(b"")


def test_static_cookie_crumb_auth_strategy_adds_headers_and_params():
    strategy = StaticCookieCrumbAuthStrategy(cookie="A1=session-token", crumb="crumb-token")

    prepared = strategy.prepare({"date": 1782086400}, {"User-Agent": "QuanTerm"}, lambda *_args, **_kwargs: None, 20)

    assert prepared.params == {"date": 1782086400, "crumb": "crumb-token"}
    assert prepared.headers["Cookie"] == "A1=session-token"
    assert prepared.headers["User-Agent"] == "QuanTerm"


def test_yahoo_session_auth_strategy_fetches_cookie_session_and_crumb():
    opener = FakeYahooOpener()
    strategy = YahooSessionAuthStrategy(opener=opener)

    prepared = strategy.prepare({"date": 1782086400}, {"User-Agent": "QuanTerm"}, lambda *_args, **_kwargs: None, 20)

    assert prepared.params == {"date": 1782086400, "crumb": "crumb-token"}
    assert prepared.opener == opener.open
    assert opener.urls == [
        "https://finance.yahoo.com/quote/AAPL/",
        "https://query2.finance.yahoo.com/v1/test/getcrumb",
    ]


def test_yahoo_session_auth_strategy_ignores_seed_404_when_crumb_succeeds():
    opener = Seed404YahooOpener()
    strategy = YahooSessionAuthStrategy(opener=opener)

    prepared = strategy.prepare({"date": 1782086400}, {"User-Agent": "QuanTerm"}, lambda *_args, **_kwargs: None, 20)

    assert prepared.params == {"date": 1782086400, "crumb": "crumb-token"}
    assert opener.urls == [
        "https://finance.yahoo.com/quote/AAPL/",
        "https://query2.finance.yahoo.com/v1/test/getcrumb",
    ]
