"""quanterm_kit: helpers QuanTerm copies into every notebook runtime (folder quanterm_data/) next to the training sets it sends.

Standalone on purpose (pandas and numpy only; joblib to save models) so it runs on Colab, Kaggle or any GPU box
without QuanTerm installed:

    import quanterm_kit as qt
    X, y, meta = qt.load('aapl-direction-model')
    oos, folds = qt.cross_validate(model, X, y, meta)      # purged walk-forward, the same as QuanTerm's
    qt.save_model(model, meta, oos=oos, folds=folds)        # then "Import model" in QuanTerm

Saved models must follow the scikit-learn API (``fit``, ``predict``; ``predict_proba`` for classification),
e.g. scikit-learn, XGBoost, LightGBM or CatBoost estimators, or a wrapper around a PyTorch network.
"""
import json
import os
import time

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.abspath(__file__))


def folder(name):
    path = os.path.join(ROOT, name)
    if not os.path.isdir(path):
        sets = sorted(entry for entry in os.listdir(ROOT) if os.path.isfile(os.path.join(ROOT, entry, 'meta.json')))
        raise FileNotFoundError(f'no training set {name!r}; QuanTerm sent: {", ".join(sets) or "nothing yet"}')
    return path


def training_sets():
    return sorted(entry for entry in os.listdir(ROOT) if os.path.isfile(os.path.join(ROOT, entry, 'meta.json')))


def load(name):
    """(X features, y label, meta) for a training set QuanTerm sent; indexed by session date."""
    path = folder(name)
    with open(os.path.join(path, 'meta.json')) as handle:
        meta = json.load(handle)
    data = pd.read_csv(os.path.join(path, 'data.csv'), index_col='date', parse_dates=['date'])
    return data[meta['features']], data['label'], meta


def prices(name):
    """Close prices of the primary instrument over the training range (for plots and backtests)."""
    return pd.read_csv(os.path.join(folder(name), 'data.csv'), index_col='date', parse_dates=['date'])['close']


def splits(n, meta, min_train=60):
    """Train/test index pairs, identical to QuanTerm's validation (quanterm.ml.validation.splits): purged and embargoed."""
    spec, horizon = meta['validation'], int(meta['label']['horizon'])
    k, embargo = int(spec['splits']), int(spec['embargo'])
    if spec['scheme'] == 'walk_forward':
        size = (n - min_train) // k
        if size < 5:
            raise ValueError('not enough labeled rows for this many walk-forward splits')
        for fold in range(k):
            start = min_train + fold * size
            stop = n if fold == k - 1 else start + size
            train = np.arange(0, max(start - horizon, 0))
            if len(train) >= 20:
                yield train, np.arange(start, stop)
        return
    edges = np.linspace(0, n, k + 1, dtype=int)
    for fold in range(k):
        start, stop = edges[fold], edges[fold + 1]
        index = np.arange(n)
        keep = (index + horizon < start) | (index >= stop + embargo)
        train = index[keep]
        if len(train) >= 20 and stop > start:
            yield train, np.arange(start, stop)


def _score(model, X, task):
    return model.predict_proba(X)[:, 1] if task == 'classification' else model.predict(X)


def cross_validate(model, X, y, meta, fit=None):
    """Out-of-sample scores and per-fold metrics. ``fit(model, X_train, y_train)`` overrides plain ``model.fit``."""
    from sklearn.base import clone
    task = meta['task']
    oos = pd.Series(np.nan, index=X.index)
    folds = []
    for number, (train, test) in enumerate(splits(len(X), meta)):
        fitted = clone(model)
        started = time.time()
        (fit or (lambda m, a, b: m.fit(a, b)))(fitted, X.iloc[train], y.iloc[train])
        score = _score(fitted, X.iloc[test], task)
        oos.iloc[test] = score
        row = {'fold': number + 1, 'train_rows': int(len(train)), 'test_rows': int(len(test)), 'seconds': round(time.time() - started, 1),
               'test_start': X.index[test[0]].strftime('%Y-%m-%d'), 'test_end': X.index[test[-1]].strftime('%Y-%m-%d')}
        actual = y.iloc[test].to_numpy()
        if task == 'classification':
            row['accuracy'] = float(np.mean((score >= 0.5) == actual))
            if len(set(actual)) > 1:
                from sklearn.metrics import roc_auc_score
                row['auc'] = float(roc_auc_score(actual, score))
        else:
            row['rank_ic'] = float(pd.Series(score).corr(pd.Series(actual), method='spearman'))
        folds.append(row)
        print(f"fold {row['fold']}: " + ', '.join(f'{key} {value:.3f}' for key, value in row.items() if key in ('auc', 'accuracy', 'rank_ic')), flush=True)
    return oos.dropna(), folds


def save_model(model, meta, oos=None, folds=None, name=None, notes=''):
    """Saves a fitted model with its out-of-sample scores for QuanTerm's "Import model"; returns the folder."""
    import joblib
    path = folder(meta['set'])
    try:
        import sklearn
        version = sklearn.__version__
    except ImportError:
        version = None
    if not hasattr(model, 'predict') or (meta['task'] == 'classification' and not hasattr(model, 'predict_proba')):
        raise TypeError('the model needs predict (and predict_proba for classification)')
    joblib.dump(model, os.path.join(path, 'model.joblib'), compress=3)
    record = {'name': name or meta['name'], 'notes': notes, 'sklearn_version': version, 'saved_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
              'model_class': f'{type(model).__module__}.{type(model).__name__}', 'folds': folds or [],
              'oos': {'dates': [d.strftime('%Y-%m-%d') for d in oos.index], 'score': [float(v) for v in oos.to_numpy()]} if oos is not None else None}
    with open(os.path.join(path, 'model.json'), 'w') as handle:
        json.dump(record, handle)
    print(f'saved {record["model_class"]} to {path}; use "Import model" in QuanTerm', flush=True)
    return path


def environment():
    """Python, CPU, memory and GPU of this runtime."""
    import platform
    out = {'python': platform.python_version(), 'cpus': os.cpu_count(), 'gpu': None}
    try:
        pages, size = os.sysconf('SC_PHYS_PAGES'), os.sysconf('SC_PAGE_SIZE')
        out['memory_gb'] = round(pages * size / 1024 ** 3, 1)
    except (ValueError, OSError, AttributeError):
        out['memory_gb'] = None
    try:
        import subprocess
        found = subprocess.run(['nvidia-smi', '--query-gpu=name,memory.total', '--format=csv,noheader'], capture_output=True, text=True, timeout=10)
        if found.returncode == 0 and found.stdout.strip():
            out['gpu'] = '; '.join(line.strip() for line in found.stdout.strip().splitlines())
    except (OSError, ValueError, Exception):
        pass
    return out
