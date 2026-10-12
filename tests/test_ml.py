"""ML signal models: labels, leakage-safe validation, training, registry and backtesting a model."""
from time import monotonic, sleep

import numpy as np
import pandas as pd
import pytest

from quanterm.ml import labels, models, validation
from quanterm.ml.registry import ModelStore, load_artifact
from quanterm.ml.train import train, validate_request
from quanterm.storage.research import ResearchStore
from services.api import create_app


@pytest.fixture(autouse=True)
def model_dir(tmp_path, monkeypatch):
    monkeypatch.setenv('QUANTERM_MODEL_DIR', str(tmp_path / 'models'))


def ar_rows(symbol='AR', n=700, phi=0.35, seed=4):
    rng = np.random.default_rng(seed)
    returns = np.zeros(n)
    for t in range(1, n):
        returns[t] = phi * returns[t - 1] + rng.normal(0, 0.01)
    close = 100 * np.exp(np.cumsum(returns))
    days = pd.bdate_range('2021-01-01', periods=n)
    return [{'symbol': symbol, 'timestamp': d.strftime('%Y-%m-%d'), 'open': float(c), 'high': float(c * 1.002), 'low': float(c * 0.998), 'close': float(c), 'volume': 1000} for d, c in zip(days, close)]


def test_labels_only_look_forward_and_respect_the_horizon():
    close = pd.Series([100, 101, 99, 102, 103, 100.0])
    direction = labels.build(close, {'type': 'direction', 'horizon': 2, 'threshold': 0.0})
    assert direction.tolist()[:4] == [0.0, 1.0, 1.0, 0.0] and direction.iloc[-2:].isna().all()
    forward = labels.build(close, {'type': 'forward_return', 'horizon': 1})
    assert forward.iloc[0] == pytest.approx(0.01)
    barrier = labels.build(pd.Series(np.r_[np.full(30, 100.0) + np.random.default_rng(1).normal(0, 0.5, 30), 130.0, 130.0]),
                           {'type': 'triple_barrier', 'horizon': 2, 'profit': 2.0, 'stop': 1.0, 'vol_window': 10})
    assert barrier.iloc[29] == 1.0
    with pytest.raises(ValueError, match='horizon'):
        labels.validate({'type': 'direction', 'horizon': 0})


@pytest.mark.parametrize('scheme', validation.SCHEMES)
def test_folds_never_train_on_labels_that_overlap_the_test_window(scheme):
    spec = validation.validate({'scheme': scheme, 'splits': 5}, horizon=10)
    seen = set()
    for train_idx, test_idx in validation.splits(600, spec, horizon=10):
        start, stop = test_idx[0], test_idx[-1] + 1
        overlap = train_idx[(train_idx + 10 >= start) & (train_idx < stop + spec['embargo'])]
        assert overlap.size == 0
        seen.update(test_idx.tolist())
    assert len(seen) > 300


def test_model_specs_are_validated_against_the_task():
    assert models.validate({'type': 'random_forest', 'params': {'n_estimators': 50}}, 'classification')['params']['max_depth'] == 5
    with pytest.raises(ValueError, match='regression model'):
        models.validate({'type': 'logistic'}, 'regression')
    with pytest.raises(ValueError, match='between'):
        models.validate({'type': 'knn', 'params': {'n_neighbors': 0}}, 'classification')
    with pytest.raises(ValueError, match='unknown parameters'):
        models.validate({'type': 'ridge', 'params': {'__class__': 1}}, 'regression')


def request(dataset_id, **extra):
    return validate_request({'name': 'AR momentum', 'instruments': [{'symbol': 'AR', 'dataset_id': dataset_id}],
                             'features_pipeline': {'blocks': [{'id': 'r1', 'op': 'returns', 'input': 'close'}, {'id': 'r2', 'op': 'lag', 'input': 'r1'}]},
                             'label': {'type': 'direction', 'horizon': 1}, 'model': {'type': 'logistic'}, 'threshold': 0.5, **extra})


def test_training_learns_real_structure_out_of_sample_and_registers_the_model(tmp_path):
    store = ResearchStore(tmp_path / 'ml.sqlite3')
    dataset = store.save_dataset({'symbol': 'AR', 'interval': '1d', 'rows': ar_rows()}, source='test', kind='history')
    result = train(request(dataset), store=store)
    record = ModelStore(store).get(result['model_id'])
    assert record['summary']['auc'] > 0.55, 'AR(1) returns are predictable from the last return'
    assert len(record['folds']) == 5 and record['importance'][0]['feature'] == 'r1'
    assert record['diagnostics']['signals'] > 0 and record['confusion']['tp'] > 0
    assert sum(point['count'] for point in record['calibration']) == len(record['oos']['score'])
    bundle = load_artifact(record['id'], record['sha256'])
    assert bundle['meta']['features'] == ['r1', 'r2'] and hasattr(bundle['estimator'], 'predict_proba')
    shuffled = ar_rows(phi=0.0, seed=9)
    noise = store.save_dataset({'symbol': 'AR', 'interval': '1d', 'rows': shuffled}, source='test', kind='history')
    baseline = ModelStore(store).get(train(request(noise), store=store)['model_id'])
    assert abs(baseline['summary']['auc'] - 0.5) < 0.06, 'no structure → no out-of-sample edge'


def test_tampered_or_incompatible_artifacts_are_refused(tmp_path):
    import joblib
    from quanterm.ml.registry import _path
    store = ResearchStore(tmp_path / 'ml.sqlite3')
    dataset = store.save_dataset({'symbol': 'AR', 'interval': '1d', 'rows': ar_rows(n=400)}, source='test', kind='history')
    key = train(request(dataset), store=store)['model_id']
    record = ModelStore(store).get(key)
    bundle = joblib.load(_path(key))
    bundle['meta']['sklearn_version'] = '0.1.0'
    joblib.dump(bundle, _path(key))
    with pytest.raises(ValueError, match='changed on disk'):
        load_artifact(key, record['sha256'])
    with pytest.raises(ValueError, match='scikit-learn 0.1.0'):
        load_artifact(key)


def wait(client, key):
    deadline = monotonic() + 60
    while monotonic() < deadline:
        job = client.get(f'/v1/research/jobs/{key}').json
        if job['status'] in ('succeeded', 'failed', 'cancelled'):
            return job
        sleep(0.1)
    pytest.fail('training did not finish')


def test_ml_api_train_predict_backtest_and_delete(tmp_path):
    store = ResearchStore(tmp_path / 'api.sqlite3')
    client = create_app(store=store).test_client()
    rows = ar_rows(n=500)
    dataset = store.save_dataset({'symbol': 'AR', 'interval': '1d', 'rows': rows}, source='test', kind='history')
    catalog = client.get('/v1/ml/catalog').json
    assert {'logistic', 'gradient_boosting', 'ridge'} <= {m['key'] for m in catalog['models']}
    bad = client.post('/v1/ml/train', json={'instruments': ['AR'], 'features_pipeline': {'blocks': []}, 'label': {'type': 'direction'}, 'model': {'type': 'logistic'}})
    assert bad.status_code == 400
    body = {'name': 'API model', 'instruments': [{'symbol': 'AR', 'dataset_id': dataset}], 'features_pipeline': {'blocks': [{'id': 'r1', 'op': 'returns', 'input': 'close'}]},
            'label': {'type': 'direction', 'horizon': 1}, 'model': {'type': 'gradient_boosting', 'params': {'max_iter': 50}}, 'validation': {'scheme': 'purged_kfold', 'splits': 4}}
    job = wait(client, client.post('/v1/ml/train', json=body).json['id'])
    assert job['status'] == 'succeeded', job['error']
    key = job['result']['model_id']
    assert client.get('/v1/ml/models').json['models'][0]['id'] == key
    assert client.get(f'/v1/ml/models/{key}').json['validation']['scheme'] == 'purged_kfold'
    prediction = client.post(f'/v1/ml/models/{key}/predict', json={'instruments': [{'symbol': 'AR', 'dataset_id': dataset}]}).json
    assert prediction['signal'] in ('long', 'flat') and 0 <= prediction['score'] <= 1
    strategy = client.post(f'/v1/ml/models/{key}/to-strategy', json={'name': 'ML strategy', 'threshold': 0.52}).json
    assert strategy['definition'] == {'kind': 'model', 'model_id': key, 'threshold': 0.52}
    report = client.post('/v1/backtests', json={'rows': rows[-300:], 'config': {'symbol': 'AR', 'strategy_id': strategy['id']}}).json
    assert report['manifest']['config']['strategy'] == 'model' and report['fills']
    assert client.delete(f'/v1/ml/models/{key}').status_code == 200
    assert client.get(f'/v1/ml/models/{key}').status_code == 404
