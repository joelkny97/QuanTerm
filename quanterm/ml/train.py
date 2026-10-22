"""Train, validate and register a signal model.

Pipeline: research blocks → feature matrix (past data only) → label from future
prices → purged time-series CV → out-of-sample predictions → signal diagnostics
→ final fit on all labeled rows → registered artifact.
"""
from __future__ import annotations

import math
from typing import Any, Callable, Dict, Optional

import numpy as np
import pandas as pd

from quanterm.research import blocks
from quanterm.research.diagnostics import clean, diagnose
from quanterm.research.company import attach
from quanterm.research.context import point_in_time_panel
from quanterm.research.frame import load_panel, parse_instruments

from . import labels as label_specs
from . import models as model_specs
from . import validation

Progress = Callable[[float, str], None]
MIN_ROWS = 120


def validate_request(payload: Any) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError('expected a JSON object')
    instruments = parse_instruments(payload.get('instruments'))
    symbols = {item['symbol'] for item in instruments}
    pipeline = blocks.validate({'blocks': payload.get('features_pipeline', {}).get('blocks', [])} if isinstance(payload.get('features_pipeline'), dict) else None, symbols=symbols)
    numeric = [b['id'] for b in pipeline['blocks'] if blocks.BLOCKS[b['op']].output == 'series']
    features = payload.get('features') or numeric
    if not isinstance(features, list) or not 1 <= len(features) <= 40 or set(features) - set(numeric):
        raise ValueError('choose 1–40 numeric blocks as features')
    label = label_specs.validate(payload.get('label'))
    task = label_specs.task(label)
    name = payload.get('name') or f"{instruments[0]['symbol']} {label['type']} model"
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
        raise ValueError('model name must contain 1–80 characters')
    threshold = payload.get('threshold', 0.55 if task == 'classification' else 0.0)
    if not isinstance(threshold, (int, float)) or not math.isfinite(threshold) or (task == 'classification' and not 0.5 <= threshold < 1):
        raise ValueError('classification thresholds must be in [0.5, 1)')
    for value in (payload.get('start'), payload.get('end')):
        if value is not None:
            pd.Timestamp(value)
    return {'name': name.strip(), 'instruments': instruments, 'start': payload.get('start'), 'end': payload.get('end'), 'pipeline': pipeline,
            'features': list(features), 'label': label, 'task': task, 'model': model_specs.validate(payload.get('model'), task),
            'validation': validation.validate(payload.get('validation'), label['horizon']), 'threshold': float(threshold)}


def feature_frame(pipeline: Dict[str, Any], features: list, frame: pd.DataFrame, panel: Dict[str, pd.DataFrame]) -> pd.DataFrame:
    values = blocks.evaluate({'blocks': pipeline['blocks']}, frame, panel)
    return values[features].astype(float)


def _metrics(task: str, y: np.ndarray, prediction: np.ndarray, score: np.ndarray) -> Dict[str, Any]:
    from sklearn import metrics
    if task == 'classification':
        out = {'accuracy': metrics.accuracy_score(y, prediction), 'precision': metrics.precision_score(y, prediction, zero_division=0),
               'recall': metrics.recall_score(y, prediction, zero_division=0), 'base_rate': float(np.mean(y))}
        if len(set(y)) > 1:
            out['auc'] = metrics.roc_auc_score(y, score)
            out['log_loss'] = metrics.log_loss(y, np.clip(score, 1e-6, 1 - 1e-6))
        return {key: clean(value) for key, value in out.items()}
    ic = pd.Series(score).corr(pd.Series(y), method='spearman') if np.std(score) > 0 else None
    return {key: clean(value) for key, value in {'mse': metrics.mean_squared_error(y, prediction), 'mae': metrics.mean_absolute_error(y, prediction),
                                                  'r2': metrics.r2_score(y, prediction), 'rank_ic': ic}.items()}


def _score(estimator: Any, task: str, X: np.ndarray) -> np.ndarray:
    return estimator.predict_proba(X)[:, 1] if task == 'classification' else estimator.predict(X)


def training_data(request: Dict[str, Any], *, store: Any, fetch: Optional[Callable] = None, progress: Progress = lambda *_: None) -> Dict[str, Any]:
    """Features and labels for a validated request: {'data' (features + '__label', complete rows only), 'frame', 'labels', 'sources'}."""
    from quanterm.research.lab import _saving, default_fetch
    panel, sources = load_panel(request['instruments'], store=store, fetch=_saving(fetch or default_fetch, store), start=request['start'], end=request['end'], progress=progress)
    symbol = request['instruments'][0]['symbol']
    frame = panel[symbol]
    X_all = feature_frame(request['pipeline'], request['features'], frame, attach(point_in_time_panel(panel, symbol), symbol, request['pipeline']))
    y_all = label_specs.build(frame['close'], request['label'])
    data = pd.concat([X_all, y_all.rename('__label')], axis=1).dropna()
    if len(data) < MIN_ROWS:
        raise ValueError(f'only {len(data)} rows have every feature and a label; need {MIN_ROWS}+ (widen the range or shorten windows)')
    if request['task'] == 'classification' and data['__label'].nunique() < 2:
        raise ValueError('every label has the same class; adjust the horizon or threshold')
    return {'data': data, 'frame': frame, 'labels': y_all, 'sources': sources}


def evaluate_oos(task: str, threshold: float, tested: pd.Series, labels: pd.Series, close: pd.Series) -> Dict[str, Any]:
    """Signal diagnostics, calibration and confusion for out-of-sample scores (dated, NaN-free)."""
    # Long when the score clears the threshold, evaluated only where folds produced predictions.
    position = (tested >= threshold).astype(float) if task == 'classification' else (tested > threshold).astype(float)
    close = close.reindex(tested.index)
    out: Dict[str, Any] = {'diagnostics': diagnose(close, position, tested), 'calibration': None, 'confusion': None,
                           'oos': {'timestamps': [t.strftime('%Y-%m-%d') for t in tested.index], 'score': [clean(v) for v in tested.to_numpy()],
                                   'close': [clean(v) for v in close.to_numpy()]}}
    if task == 'classification':
        labelled = labels.reindex(tested.index)
        bins = pd.cut(tested, np.linspace(0, 1, 11), include_lowest=True)
        grouped = pd.DataFrame({'score': tested, 'label': labelled}).groupby(bins, observed=True)
        out['calibration'] = [{'predicted': clean(g['score'].mean()), 'observed': clean(g['label'].mean()), 'count': int(len(g))} for _, g in grouped if len(g)]
        actual, predicted = labelled.to_numpy(), tested.to_numpy() >= threshold
        out['confusion'] = {'tp': int(((predicted == 1) & (actual == 1)).sum()), 'fp': int(((predicted == 1) & (actual == 0)).sum()),
                            'fn': int(((predicted == 0) & (actual == 1)).sum()), 'tn': int(((predicted == 0) & (actual == 0)).sum())}
    return out


def train(request: Dict[str, Any], *, store: Any, fetch: Optional[Callable] = None, progress: Progress = lambda *_: None) -> Dict[str, Any]:
    from sklearn.base import clone
    from sklearn.inspection import permutation_importance
    from .registry import ModelStore, save_artifact

    prepared = training_data(request, store=store, fetch=fetch, progress=progress)
    data, frame, y_all, sources = prepared['data'], prepared['frame'], prepared['labels'], prepared['sources']
    symbol = request['instruments'][0]['symbol']
    X, y = data[request['features']].to_numpy(), data['__label'].to_numpy()
    task, horizon = request['task'], request['label']['horizon']
    estimator = model_specs.build(request['model'])

    folds, oos = [], pd.Series(np.nan, index=data.index)
    plan = list(validation.splits(len(data), request['validation'], horizon))
    if not plan:
        raise ValueError('validation produced no usable folds; widen the range')
    for number, (train_idx, test_idx) in enumerate(plan):
        progress(0.45 + 0.35 * number / len(plan), f'fold {number + 1}/{len(plan)}')
        y_train = y[train_idx]
        if task == 'classification' and len(set(y_train)) < 2:
            continue
        fitted = clone(estimator).fit(X[train_idx], y_train)
        score = _score(fitted, task, X[test_idx])
        prediction = (score >= 0.5).astype(float) if task == 'classification' else score
        oos.iloc[test_idx] = score
        folds.append({'fold': number + 1, 'train_rows': int(len(train_idx)), 'test_rows': int(len(test_idx)),
                      'test_start': data.index[test_idx[0]].strftime('%Y-%m-%d'), 'test_end': data.index[test_idx[-1]].strftime('%Y-%m-%d'),
                      **_metrics(task, y[test_idx], prediction, score)})
        last = (fitted, test_idx)
    if not folds:
        raise ValueError('no fold had both label classes in training data')

    progress(0.82, 'importance')
    fitted, test_idx = last
    importance = permutation_importance(fitted, X[test_idx], y[test_idx], n_repeats=5, random_state=7, scoring='roc_auc' if task == 'classification' and len(set(y[test_idx])) > 1 else None)
    ranked = sorted(zip(request['features'], importance.importances_mean, importance.importances_std), key=lambda item: -item[1])

    evaluated = evaluate_oos(task, request['threshold'], oos.dropna(), y_all, frame['close'])

    progress(0.9, 'final fit')
    final = clone(estimator).fit(X, y)
    summary_keys = ('auc', 'accuracy', 'precision') if task == 'classification' else ('rank_ic', 'r2', 'mae')
    summary = {key: clean(np.nanmean([fold[key] for fold in folds if fold.get(key) is not None])) if any(fold.get(key) is not None for fold in folds) else None for key in summary_keys}
    meta = {'name': request['name'], 'symbol': symbol, 'task': task, 'model': request['model'], 'label': request['label'], 'pipeline': request['pipeline'],
            'features': request['features'], 'threshold': request['threshold'], 'validation': request['validation'], 'instruments': request['instruments'],
            'train_start': data.index[0].strftime('%Y-%m-%d'), 'train_end': data.index[-1].strftime('%Y-%m-%d'), 'rows': int(len(data)), 'summary': summary}
    record = save_artifact(final, meta)
    ModelStore(store).register({**record, 'folds': folds, 'importance': [{'feature': f, 'mean': clean(m), 'std': clean(s)} for f, m, s in ranked],
                                **evaluated, 'sources': sources})
    progress(0.98, 'saved')
    return {'kind': 'ml', 'model_id': record['id']}


def predict_latest(model_id: str, *, store: Any, instruments: Optional[list] = None, fetch: Optional[Callable] = None) -> Dict[str, Any]:
    """Score the most recent bar with a registered model (fetches or loads its instruments)."""
    from quanterm.research.lab import default_fetch
    from .registry import ModelStore, load_artifact
    record = ModelStore(store).get(model_id)
    bundle = load_artifact(model_id, record.get('sha256'))
    meta = bundle['meta']
    end = pd.Timestamp.now(tz='UTC').strftime('%Y-%m-%d')
    start = (pd.Timestamp.now(tz='UTC') - pd.Timedelta(days=3 * 365)).strftime('%Y-%m-%d')
    chosen = parse_instruments(instruments) if instruments else [{'symbol': item['symbol']} for item in meta['instruments']]
    fetching = any('dataset_id' not in item for item in chosen)
    # Saved datasets are scored on their own history; fetched instruments use the last three years.
    panel, _ = load_panel(chosen, store=store, fetch=fetch or default_fetch, start=start if fetching else None, end=end if fetching else None)
    features = feature_frame(meta['pipeline'], meta['features'], panel[meta['symbol']], attach(point_in_time_panel(panel, meta['symbol']), meta['symbol'], meta['pipeline'])).dropna()
    if features.empty:
        raise ValueError('not enough recent data to compute every feature')
    score = float(_score(bundle['estimator'], meta['task'], features.iloc[[-1]].to_numpy())[0])
    long = score >= meta['threshold'] if meta['task'] == 'classification' else score > meta['threshold']
    return {'model_id': model_id, 'symbol': meta['symbol'], 'as_of': features.index[-1].strftime('%Y-%m-%d'), 'score': clean(score), 'threshold': meta['threshold'], 'signal': 'long' if long else 'flat'}
