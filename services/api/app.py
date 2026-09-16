"""Thin local Flask interface over the core research workflow."""
from __future__ import annotations

from dataclasses import asdict
from typing import Tuple, Union

from flask import Flask, Response, jsonify, render_template, request

from quanterm.research import ResearchConfig, research_backtest
from quanterm.risk import binary_kelly


def create_app() -> Flask:
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 1_000_000

    @app.get("/health")
    def health() -> Response:
        return jsonify(status="ok")

    @app.get("/")
    def index() -> str:
        return render_template("index.html")

    @app.get("/v1/strategies")
    def strategies() -> Response:
        return jsonify(strategies=["buy_and_hold", "moving_average"])

    @app.post("/v1/backtests")
    def backtests() -> Union[Response, Tuple[Response, int]]:
        payload = request.get_json()
        if not isinstance(payload, dict) or not isinstance(payload.get("rows"), list) or not isinstance(payload.get("config"), dict):
            return jsonify(error="expected rows array and config object"), 400
        if not 1 <= len(payload["rows"]) <= 2000 or not all(isinstance(row, dict) for row in payload["rows"]):
            return jsonify(error="provide 1–2000 OHLCV row objects"), 400
        params = payload["config"]
        for key, default in (("fast", 20), ("slow", 50)):
            value = params.get(key, default)
            if type(value) is not int or not 1 <= value <= 2000:
                return jsonify(error=f"{key} must be an integer in [1, 2000]"), 400
        try:
            result = research_backtest(payload["rows"], ResearchConfig(**params), source="api_inline_rows")
            return jsonify(result)
        except (ValueError, KeyError, TypeError, OverflowError) as exc:
            return jsonify(error=str(exc)), 400

    @app.post("/v1/risk/kelly")
    def kelly() -> Union[Response, Tuple[Response, int]]:
        payload = request.get_json()
        if not isinstance(payload, dict):
            return jsonify(error="expected a Kelly input object"), 400
        try:
            return jsonify(asdict(binary_kelly(**payload)))
        except (ValueError, TypeError, OverflowError) as exc:
            return jsonify(error=str(exc)), 400

    return app
