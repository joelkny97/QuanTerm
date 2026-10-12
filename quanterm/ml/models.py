"""Allow-listed scikit-learn estimators with typed parameter schemas. Definitions are data, never code."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable, Dict

Schema = Dict[str, tuple]  # name -> (kind, default, low, high)


@dataclass(frozen=True)
class ModelType:
    key: str
    label: str
    task: str
    params: Schema
    scaled: bool
    build: Callable[..., Any]


def _logistic(C):
    from sklearn.linear_model import LogisticRegression
    return LogisticRegression(C=C, max_iter=2000)


def _forest(task):
    def build(n_estimators, max_depth, min_samples_leaf):
        from sklearn.ensemble import RandomForestClassifier, RandomForestRegressor
        cls = RandomForestClassifier if task == 'classification' else RandomForestRegressor
        return cls(n_estimators=n_estimators, max_depth=max_depth or None, min_samples_leaf=min_samples_leaf, random_state=7, n_jobs=1)
    return build


def _boosting(task):
    def build(max_iter, learning_rate, max_depth):
        from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
        cls = HistGradientBoostingClassifier if task == 'classification' else HistGradientBoostingRegressor
        return cls(max_iter=max_iter, learning_rate=learning_rate, max_depth=max_depth or None, random_state=7)
    return build


def _svm(C, gamma):
    from sklearn.svm import SVC
    return SVC(C=C, gamma=gamma, probability=True, random_state=7)


def _knn(task):
    def build(n_neighbors):
        from sklearn.neighbors import KNeighborsClassifier, KNeighborsRegressor
        return (KNeighborsClassifier if task == 'classification' else KNeighborsRegressor)(n_neighbors=n_neighbors)
    return build


def _ridge(alpha):
    from sklearn.linear_model import Ridge
    return Ridge(alpha=alpha)


def _lasso(alpha):
    from sklearn.linear_model import Lasso
    return Lasso(alpha=alpha, max_iter=10000)


FOREST = {'n_estimators': ('int', 200, 10, 1000), 'max_depth': ('int', 5, 0, 50), 'min_samples_leaf': ('int', 20, 1, 500)}
BOOST = {'max_iter': ('int', 200, 10, 2000), 'learning_rate': ('float', 0.05, 0.001, 1.0), 'max_depth': ('int', 3, 0, 20)}

MODELS: Dict[str, ModelType] = {m.key: m for m in (
    ModelType('logistic', 'Logistic regression', 'classification', {'C': ('float', 1.0, 1e-4, 1e4)}, True, _logistic),
    ModelType('random_forest', 'Random forest', 'classification', FOREST, False, _forest('classification')),
    ModelType('gradient_boosting', 'Gradient boosting (histogram)', 'classification', BOOST, False, _boosting('classification')),
    ModelType('svm', 'Support vector machine (RBF)', 'classification', {'C': ('float', 1.0, 1e-3, 1e3), 'gamma': ('choice', 'scale', ('scale', 'auto'), None)}, True, _svm),
    ModelType('knn', 'k-nearest neighbours', 'classification', {'n_neighbors': ('int', 25, 1, 500)}, True, _knn('classification')),
    ModelType('ridge', 'Ridge regression', 'regression', {'alpha': ('float', 1.0, 1e-6, 1e6)}, True, _ridge),
    ModelType('lasso', 'Lasso regression', 'regression', {'alpha': ('float', 1e-4, 1e-8, 10.0)}, True, _lasso),
    ModelType('random_forest_reg', 'Random forest regressor', 'regression', FOREST, False, _forest('regression')),
    ModelType('gradient_boosting_reg', 'Gradient boosting regressor', 'regression', BOOST, False, _boosting('regression')),
    ModelType('knn_reg', 'k-nearest neighbours regressor', 'regression', {'n_neighbors': ('int', 25, 1, 500)}, True, _knn('regression')),
)}


def catalog() -> list[Dict[str, Any]]:
    return [{'key': m.key, 'label': m.label, 'task': m.task,
             'params': [{'name': name, 'kind': kind, 'default': default, 'min': low if kind != 'choice' else None, 'max': high, 'choices': list(low) if kind == 'choice' else None}
                        for name, (kind, default, low, high) in m.params.items()]} for m in MODELS.values()]


def validate(spec: Any, task: str) -> Dict[str, Any]:
    if not isinstance(spec, dict) or spec.get('type') not in MODELS:
        raise ValueError(f'model type must be one of {", ".join(MODELS)}')
    model = MODELS[spec['type']]
    if model.task != task:
        raise ValueError(f'{model.label} is a {model.task} model; the label needs a {task} model')
    supplied = spec.get('params') or {}
    if not isinstance(supplied, dict) or set(supplied) - set(model.params):
        raise ValueError(f'unknown parameters for {model.label}')
    params = {}
    for name, (kind, default, low, high) in model.params.items():
        value = supplied.get(name, default)
        if kind == 'choice':
            if value not in low:
                raise ValueError(f'{name} must be one of {", ".join(low)}')
        elif isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high or (kind == 'int' and int(value) != value):
            raise ValueError(f'{name} must be a {"whole " if kind == "int" else ""}number between {low:g} and {high:g}')
        params[name] = int(value) if kind == 'int' else float(value) if kind == 'float' else value
    return {'type': model.key, 'params': params}


def build(spec: Dict[str, Any]):
    """Fresh estimator; linear, SVM and kNN models standardize features inside the pipeline."""
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    model = MODELS[spec['type']]
    estimator = model.build(**spec['params'])
    return make_pipeline(StandardScaler(), estimator) if model.scaled else estimator
