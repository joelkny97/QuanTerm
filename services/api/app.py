"""Thin local Flask interface over the core research workflow."""
from __future__ import annotations

import os
from uuid import uuid4
from pathlib import Path
from dataclasses import asdict
from typing import Any, Dict, Optional, Tuple, Union

from dotenv import load_dotenv
from flask import Flask, Response, jsonify, render_template, request
from werkzeug.exceptions import HTTPException

load_dotenv()  # repo-root .env for local dev; Docker sets credentials via compose.yaml instead

from quanterm.research import ResearchConfig, research_backtest
from quanterm.risk import binary_kelly
from quanterm.risk.calculators import historical_tail_risk, stop_position_size, volatility_target, portfolio_risk, minimum_variance_weights
from quanterm.strategies import STRATEGIES
from quanterm.feeds.market_data import YahooResearchData, MarketDataProviderError
from quanterm.feeds.history import MAX_BARS, HistoryService, describe
from .jobs import JobCapacityError, JobQueue, make_jobs, worker_status
from .workspace import workspace_routes
from .trading import trading_routes
from .objects import object_routes
from .markets import market_routes
from .research import research_routes
from .connectors import connector_routes
from .fundamentals import fundamentals_routes
from .signals import signal_routes
from .balance import balance_routes
from .bulk import bulk_routes
from .sources import source_routes
from .notebooks import notebook_routes
from .universe import universe_routes
from .news import news_routes
from .llm import llm_routes
from .admin import install_console
from .auth import auth_enabled, auth_routes, install as install_auth
from quanterm.auth.store import AuthStore
from quanterm.storage import ResearchStore
from quanterm.storage.strategies import StrategyStore
from quanterm.strategies.builder import strategy_catalog
from quanterm.feeds.workspace import ResearchDataHub


def _backtest_input(payload: Any, store: Any = None) -> Tuple[list[Dict[str, Any]], ResearchConfig]:
    """Rows come inline (up to 2,000) or from a saved dataset (up to the history limit)."""
    if isinstance(payload, dict) and isinstance(payload.get("dataset_id"), str) and "rows" not in payload:
        dataset = store.dataset(payload["dataset_id"]) if store is not None else None
        if dataset is None:
            raise ValueError("dataset not found")
        if dataset.get("interval", "1d") != "1d":
            raise ValueError("backtests use daily datasets")
        payload, limit = {**payload, "rows": dataset["rows"]}, MAX_BARS
    else:
        limit = 2000
    if not isinstance(payload, dict) or not isinstance(payload.get("rows"), list) or not isinstance(payload.get("config"), dict):
        raise ValueError("expected rows array (or dataset_id) and config object")
    if not 1 <= len(payload["rows"]) <= limit or not all(isinstance(row, dict) for row in payload["rows"]):
        raise ValueError(f"provide 1–{limit:,} OHLCV row objects")
    for key, default in (("fast", 20), ("slow", 50)):
        value = payload["config"].get(key, default)
        if type(value) is not int or not 1 <= value <= 2000:
            raise ValueError(f"{key} must be an integer in [1, 2000]")
    return payload["rows"], ResearchConfig(**payload["config"])


def create_app(job_service: Optional[JobQueue] = None, market_data: Optional[YahooResearchData] = None, store: Optional[ResearchStore] = None, hub: Optional[ResearchDataHub] = None, board: Optional[Any] = None,
               fundamentals: Optional[Any] = None, events: Optional[Any] = None, live: Optional[Any] = None, news: Optional[Any] = None,
               graph: Optional[Any] = None, llm: Optional[Any] = None, auth: Optional[bool] = None) -> Flask:
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 1_000_000
    # Keep insertion order: ranked mappings (trending tickers, co-mentions, contributions) are ordered by count.
    app.json.sort_keys = False
    database = store if store is not None else ResearchStore(os.environ.get("DATABASE_URL") or os.environ.get("QUANTERM_DB_PATH", str(Path(__file__).resolve().parents[2] / "artifacts/quanterm.sqlite3")))
    # Users first: every request is resolved to its user (or rejected) before any other route runs.
    users = AuthStore(database)
    signed_in = auth_enabled(auth)
    install_auth(app, users, enabled=signed_in)
    app.register_blueprint(auth_routes(users, enabled=signed_in))
    install_console(app, users)  # Flask-Admin at /admin, same sign-in, admins only
    from quanterm.tracing.gate import TracingGate
    from .tracing import tracing_routes
    app.register_blueprint(tracing_routes(TracingGate(database, users)))
    app.extensions['users'] = users
    definitions = StrategyStore(database)
    data_hub = hub if hub is not None else ResearchDataHub()
    history = HistoryService(data_hub)
    app.register_blueprint(fundamentals_routes(history, fundamentals, events, database))
    app.register_blueprint(signal_routes(database, history, live))
    app.register_blueprint(news_routes(database, news))
    database.seed_watchlist()
    jobs = job_service if job_service is not None else make_jobs(database, 'research', on_complete=database.save_run)
    app.register_blueprint(workspace_routes(database, data_hub))
    app.register_blueprint(trading_routes(database, data_hub))
    app.register_blueprint(market_routes(board))
    app.register_blueprint(research_routes(database))
    app.register_blueprint(universe_routes(database, graph))
    app.register_blueprint(llm_routes(database, llm))
    app.register_blueprint(balance_routes(database))
    app.register_blueprint(bulk_routes(database))
    app.register_blueprint(source_routes(database))
    app.register_blueprint(notebook_routes(database))
    app.register_blueprint(connector_routes(database))
    from services.autoquant import autoquant_routes
    app.register_blueprint(autoquant_routes(database))
    app.extensions["research_jobs"] = jobs
    app.register_blueprint(object_routes(database, jobs, app.extensions["paper_jobs"]))
    data_service = market_data

    @app.errorhandler(HTTPException)
    def http_error(error: HTTPException) -> Tuple[Response, int]:
        return jsonify(error=error.description), error.code or 500

    @app.get("/health")
    def health() -> Response:
        with database.connect() as connection:
            connection.execute("SELECT 1")
        return jsonify(status="ok")

    @app.get("/")
    def index() -> str:
        return render_template("index.html")

    @app.get("/v1/strategies")
    def strategies() -> Response:
        return jsonify(strategies=list(STRATEGIES), catalog=strategy_catalog(), saved=definitions.list())

    @app.post('/v1/strategies')
    def save_strategy():
        try:
            data = request.get_json()
            if not isinstance(data, dict):
                raise ValueError('expected a JSON object')
            return jsonify(definitions.save(data.get('name'), data.get('definition'))), 201
        except (ValueError, TypeError) as exc:
            return jsonify(error=str(exc)), 400

    @app.get('/v1/strategies/<key>')
    def saved_strategy(key):
        try:
            return jsonify(definitions.get(key))
        except ValueError as exc:
            return jsonify(error=str(exc)), 404

    def resolved_input():
        data = request.get_json()
        if not isinstance(data, dict):
            raise ValueError('expected a JSON object')
        return {**data, 'config':definitions.resolve(data.get('config'))}

    @app.post("/v1/backtests")
    def backtests() -> Union[Response, Tuple[Response, int]]:
        try:
            rows, config = _backtest_input(resolved_input(), database)
            result = research_backtest(rows, config, source="api_inline_rows")
            database.save_run(uuid4().hex, result)
            return jsonify(result)
        except (ValueError, KeyError, TypeError, OverflowError) as exc:
            return jsonify(error=str(exc)), 400

    @app.post("/v1/backtests/jobs")
    def submit_backtest() -> Tuple[Response, int]:
        try:
            rows, config = _backtest_input(resolved_input(), database)
            job = jobs.submit(rows, config)
        except (ValueError, KeyError, TypeError, OverflowError) as exc:
            return jsonify(error=str(exc)), 400
        except JobCapacityError as exc:
            response = jsonify(error=str(exc))
            response.headers["Retry-After"] = "2"
            return response, 503
        response = jsonify(job)
        response.headers["Location"] = f"/v1/jobs/{job['id']}"
        return response, 202

    @app.get("/v1/jobs")
    def list_jobs() -> Response:
        current = jobs.list()
        ids = {job["id"] for job in current}
        saved = [job for job in database.runs() if job["id"] not in ids]
        return jsonify(jobs=current + saved, retention="sqlite_completed_runs", max_bars=2000)

    @app.get("/v1/jobs/<job_id>")
    def get_job(job_id: str) -> Union[Response, Tuple[Response, int]]:
        job = jobs.get(job_id)
        if job is None:
            job = next((item for item in database.runs() if item["id"] == job_id), None)
        if job is None:
            return jsonify(error="run not found; it may have expired or the API restarted"), 404
        return jsonify(job)

    @app.post("/v1/jobs/<job_id>/cancel")
    def cancel_job(job_id: str) -> Union[Response, Tuple[Response, int]]:
        try:
            job = jobs.cancel(job_id)
        except ValueError as exc:
            return jsonify(error=str(exc)), 409
        if job is None:
            return jsonify(error="job not found"), 404
        return jsonify(job)

    @app.get("/v1/job-activity")
    def job_activity() -> Response:
        """Recent queue records across job kinds, for the jobs tray."""
        queues = [jobs, app.extensions["paper_jobs"], *app.extensions["lab_jobs"].values()]
        recent = sorted((job for queue in queues for job in queue.list()), key=lambda job: job["created_at"], reverse=True)[:20]
        return jsonify(backend=jobs.backend, jobs=recent)

    @app.get("/v1/workers")
    def workers() -> Response:
        return jsonify(worker_status(jobs.backend))

    @app.get("/v1/runs/<job_id>")
    def get_run(job_id: str) -> Union[Response, Tuple[Response, int]]:
        job = jobs.get(job_id, include_result=True)
        if job is None:
            saved = database.run(job_id)
            if saved is not None:
                return jsonify(saved)
        if job is None:
            return jsonify(error="run not found; it may have expired or the API restarted"), 404
        if job["status"] != "succeeded":
            return jsonify(error=job["error"] or "run has not completed", status=job["status"]), 409
        return jsonify(job["result"])

    @app.post("/v1/data/history")
    def history_data() -> Union[Response, Tuple[Response, int]]:
        return fetch_data(live=False)

    @app.post("/v1/data/live")
    def live_data() -> Union[Response, Tuple[Response, int]]:
        return fetch_data(live=True)

    def fetch_data(*, live: bool) -> Union[Response, Tuple[Response, int]]:
        try:
            payload = request.get_json()
            if not isinstance(payload, dict):
                raise ValueError("expected a JSON object")
            if data_service is not None:
                result = data_service.fetch(payload, live=live)
            elif not live and _long_history(payload):
                if payload.get("refresh") not in (None, True, False):
                    raise ValueError("refresh must be true or false")
                result = history.fetch(payload.get("symbol", ""), payload.get("start"), payload.get("end"),
                                       source=payload.get("source", "yahoo_daily"), refresh=bool(payload.get("refresh")))
            else:
                result = data_hub.history(payload, live=live)
                if result.get("interval") == "1d":
                    result = describe(result)
            if not live:
                result["id"] = database.save_dataset(result, source=result.get("source", "yahoo_daily"), kind="ohlcv")
            response = jsonify(result)
            response.headers["Cache-Control"] = "no-store"
            return response
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        except MarketDataProviderError as exc:
            return jsonify(error=str(exc)), 502

    def _long_history(payload: Dict[str, Any]) -> bool:
        """Daily Yahoo history goes through the cached, chunked service; other sources fetch directly."""
        if payload.get("interval", "1d") != "1d" or payload.get("outputsize") or payload.get("function"):
            return False
        return data_hub.sources.resolve(payload.get("source", "yahoo_daily"), "history")["provider"] == "yahoo_finance"

    @app.post("/v1/data/actions")
    def corporate_actions() -> Union[Response, Tuple[Response, int]]:
        """Splits, dividends, basis and data quality for a symbol and range (served from the history cache when possible)."""
        try:
            payload = request.get_json()
            if not isinstance(payload, dict):
                raise ValueError("expected a JSON object")
            data = history.fetch(payload.get("symbol", ""), payload.get("start", "1970-01-01"), payload.get("end", "2999-12-31"),
                                 source=payload.get("source", "yahoo_daily"))
            return jsonify({key: data[key] for key in ("symbol", "source", "start", "end", "bar_count", "corporate_actions", "quality", "cached", "stale")})
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        except MarketDataProviderError as exc:
            return jsonify(error=str(exc)), 502

    @app.get("/v1/data/cache")
    def cache_entries() -> Response:
        return jsonify(enabled=history.cache is not None, entries=history.cache.entries() if history.cache is not None else [])

    @app.delete("/v1/data/cache")
    def clear_cache() -> Response:
        removed = history.cache.clear(request.args.get("source"), request.args.get("symbol", "").upper() or None) if history.cache is not None else 0
        return jsonify(removed=removed)

    @app.post("/v1/risk/kelly")
    def kelly() -> Union[Response, Tuple[Response, int]]:
        payload = request.get_json()
        if not isinstance(payload, dict):
            return jsonify(error="expected a Kelly input object"), 400
        try:
            return jsonify(asdict(binary_kelly(**payload)))
        except (ValueError, TypeError, OverflowError) as exc:
            return jsonify(error=str(exc)), 400

    @app.post("/v1/risk/<calculator>")
    def calculate_risk(calculator):
        calculators = {"tail-risk": historical_tail_risk, "position-size": stop_position_size,
                      "volatility-target": volatility_target, "portfolio": portfolio_risk,
                      "minimum-variance": minimum_variance_weights}
        if calculator not in calculators:
            return jsonify(error="unknown risk calculator"), 404
        payload = request.get_json()
        if not isinstance(payload, dict):
            return jsonify(error="expected an input object"), 400
        try:
            return jsonify(calculators[calculator](**payload))
        except (ValueError, TypeError, OverflowError) as exc:
            return jsonify(error=str(exc)), 400

    return app
