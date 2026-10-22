"""ML lab notebooks: the Jupyter protocol client, encrypted runtime tokens, notebook storage, cell runs, training sets and model import."""
import io
import json
import time

import numpy as np
import pandas as pd
import pytest
from flask import Flask

from quanterm.notebook import secrets
from quanterm.notebook.jupyter import JupyterAuthError, JupyterClient, add_output, normalize_url
from quanterm.notebook.service import KIT_DIR, NotebookService, from_ipynb, to_ipynb
from quanterm.storage.research import ResearchStore
from services.api.notebooks import notebook_routes


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv('QUANTERM_MODEL_DIR', str(tmp_path / 'models'))
    monkeypatch.setenv('QUANTERM_SECRET_KEY', 'test-secret')
    monkeypatch.setenv('QUANTERM_NOTEBOOK_DIR', str(tmp_path / 'work'))


def ar_rows(n=700, phi=0.35, seed=4):
    rng = np.random.default_rng(seed)
    returns = np.zeros(n)
    for t in range(1, n):
        returns[t] = phi * returns[t - 1] + rng.normal(0, 0.01)
    close = 100 * np.exp(np.cumsum(returns))
    days = pd.bdate_range('2021-01-01', periods=n)
    return [{'symbol': 'AR', 'timestamp': d.strftime('%Y-%m-%d'), 'open': float(c), 'high': float(c * 1.002), 'low': float(c * 0.998), 'close': float(c), 'volume': 1000}
            for d, c in zip(days, close)]


def ml_request(dataset):
    return {'name': 'AR momentum', 'instruments': [{'symbol': 'AR', 'dataset_id': dataset}],
            'features_pipeline': {'blocks': [{'id': 'r1', 'op': 'returns', 'input': 'close'}, {'id': 'r2', 'op': 'lag', 'input': 'r1'}]},
            'label': {'type': 'direction', 'horizon': 1}, 'model': {'type': 'logistic'}, 'threshold': 0.5, 'validation': {'splits': 4}}


class FakeClient:
    """In-memory Jupyter server: files, one kernel, and canned cell results."""
    def __init__(self, token='good'):
        self.token, self.files, self.kernels, self.ran, self.interrupted = token, {}, set(), [], 0

    def info(self):
        if self.token != 'good':
            raise JupyterAuthError('the server rejected the token (HTTP 403)')
        return {'version': '2.18.2'}

    def start_kernel(self, name=None):
        self.kernels.add('k1')
        return {'id': 'k1'}

    def kernel(self, kernel_id):
        return {'id': kernel_id} if kernel_id in self.kernels else None

    def shutdown(self, kernel_id):
        self.kernels.discard(kernel_id)

    def interrupt(self, kernel_id):
        self.interrupted += 1

    def restart(self, kernel_id):
        return {'id': kernel_id}

    def put_file(self, path, data):
        self.files[path] = data

    def get_file(self, path):
        if path not in self.files:
            raise KeyError(path)
        return self.files[path]

    def listing(self, path=''):
        return [{'name': name[len(path) + 1:], 'path': name, 'type': 'file'} for name in sorted(self.files) if name.startswith(path + '/')]

    def execute(self, kernel_id, code, *, on_output=lambda *_: None, timeout=None, stop=lambda: False):
        self.ran.append(code)
        if 'environment()' in code:
            return {'status': 'ok', 'execution_count': 1, 'outputs': [{'output_type': 'stream', 'name': 'stdout', 'text': '{"python": "3.11", "gpu": "Tesla T4, 15360 MiB"}\n'}]}
        if 'boom' in code:
            return {'status': 'error', 'execution_count': 2, 'outputs': [{'output_type': 'error', 'ename': 'NameError', 'evalue': "name 'boom' is not defined", 'traceback': []}]}
        outputs = [{'output_type': 'stream', 'name': 'stdout', 'text': f'ran {len(self.ran)}\n'}]
        on_output(outputs, len(self.ran))
        return {'status': 'ok', 'execution_count': len(self.ran), 'outputs': outputs}


def wait(service, task):
    for _ in range(400):
        found = service.task(task['id'])
        if found['status'] not in ('queued', 'running'):
            return found
        time.sleep(0.02)
    raise AssertionError('task did not finish')


def test_urls_outputs_and_secrets():
    assert normalize_url('https://abc.trycloudflare.com/lab/tree/x.ipynb') == 'https://abc.trycloudflare.com/'
    assert normalize_url('http://hub.example.edu/user/ada') == 'http://hub.example.edu/user/ada/'
    for bad in ('ftp://x', 'localhost:8888', 'https://x/?token=abc'):
        with pytest.raises(ValueError):
            normalize_url(bad)
    outputs = []
    for text in ('a', 'b'):
        add_output(outputs, {'header': {'msg_type': 'stream'}, 'content': {'name': 'stdout', 'text': text}})
    add_output(outputs, {'header': {'msg_type': 'display_data'}, 'content': {'data': {'image/png': 'iVBOR', 'application/x-widget': {}, 'text/plain': ['<Figure>']}}})
    assert outputs == [{'output_type': 'stream', 'name': 'stdout', 'text': 'ab'}, {'output_type': 'display_data', 'data': {'text/plain': '<Figure>', 'image/png': 'iVBOR'}, 'metadata': {}}]
    sealed = secrets.seal('tok-123456789')
    assert 'tok' not in sealed and secrets.unseal(sealed) == 'tok-123456789' and secrets.hint('tok-123456789') == '…6789'


def test_execute_speaks_the_kernel_protocol():
    sent = []

    class Socket:
        def __init__(self, replies):
            self.replies = replies

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def send(self, raw):
            sent.append(json.loads(raw))

        def recv(self, timeout=None):
            msg_id = sent[0]['header']['msg_id']
            kind, content = self.replies.pop(0)
            return json.dumps({'header': {'msg_type': kind}, 'parent_header': {'msg_id': msg_id if kind != 'other' else 'x'}, 'content': content})

    replies = [('status', {'execution_state': 'busy'}), ('execute_input', {'execution_count': 3}), ('other', {}), ('stream', {'name': 'stdout', 'text': 'hi\n'}),
               ('execute_result', {'data': {'text/plain': '42'}, 'execution_count': 3}), ('execute_reply', {'status': 'ok', 'execution_count': 3}),
               ('status', {'execution_state': 'idle'})]
    urls = []
    client = JupyterClient('https://gpu.example.com/', 'tok', connect=lambda url, **kw: urls.append((url, kw['additional_headers'])) or Socket(replies))
    result = client.execute('k1', 'print("hi"); 42')
    assert result == {'status': 'ok', 'execution_count': 3, 'outputs': [{'output_type': 'stream', 'name': 'stdout', 'text': 'hi\n'},
                                                                          {'output_type': 'execute_result', 'data': {'text/plain': '42'}, 'metadata': {}, 'execution_count': 3}]}
    assert urls[0][0].startswith('wss://gpu.example.com/api/kernels/k1/channels?session_id=') and urls[0][1] == {'Authorization': 'token tok'}
    assert sent[0]['channel'] == 'shell' and sent[0]['content']['code'] == 'print("hi"); 42'


def test_ipynb_round_trip():
    notebook = from_ipynb({'nbformat': 4, 'metadata': {}, 'cells': [
        {'cell_type': 'markdown', 'source': ['# Title\n', 'text']},
        {'cell_type': 'code', 'source': 'x = 1', 'execution_count': 4, 'outputs': [{'output_type': 'stream', 'name': 'stdout', 'text': ['a\n', 'b\n']}]},
        {'cell_type': 'raw', 'source': 'raw'}]})
    assert [cell['type'] for cell in notebook['cells']] == ['markdown', 'code', 'markdown']
    assert notebook['cells'][0]['source'] == '# Title\ntext' and notebook['cells'][1]['outputs'][0]['text'] == 'a\nb\n'
    exported = to_ipynb({'name': 'N', 'cells': notebook['cells']})
    assert exported['nbformat'] == 4 and exported['cells'][1]['execution_count'] == 4 and 'outputs' not in exported['cells'][0]
    with pytest.raises(ValueError):
        from_ipynb({'cells': 'nope'})


def test_runtimes_keep_tokens_secret_and_notebooks_run(tmp_path):
    clients = {}
    service = NotebookService(ResearchStore(tmp_path / 'nb.sqlite3'), clients=lambda runtime: clients.setdefault(runtime['id'], FakeClient(secrets.unseal(runtime.get('secret')) if runtime['kind'] != 'local' else 'good')))
    with pytest.raises(JupyterAuthError):
        service.add_runtime({'kind': 'colab', 'url': 'https://a.trycloudflare.com', 'token': 'bad'})
    clients.clear()
    with pytest.raises(ValueError, match='token'):
        service.add_runtime({'kind': 'jupyter', 'url': 'https://gpu.example.com'})
    hub = service.add_runtime({'kind': 'jupyterhub', 'url': 'https://hub.example.edu/hub', 'username': 'ada', 'token': 'good'})
    assert hub['url'] == 'https://hub.example.edu/user/ada/' and hub['token_hint'] == 'set' and 'secret' not in hub
    assert all('secret' not in item for item in service.runtimes()) and [item['id'] for item in service.runtimes()] == ['local', hub['id']]

    connected = service.connect(hub['id'])
    assert connected['connected'] and connected['environment']['gpu'] == 'Tesla T4, 15360 MiB'
    assert f'{KIT_DIR}/quanterm_kit.py' in clients[hub['id']].files

    notebook = service.create({'name': 'EDA', 'runtime_id': hub['id'], 'cells': [{'type': 'code', 'source': 'x = 1'}, {'type': 'code', 'source': 'boom'}, {'type': 'code', 'source': 'y'}]})
    cells = notebook['cells']
    with pytest.raises(ValueError, match='save'):
        service.run(notebook['id'], {'cells': [{'id': 'unknown', 'source': 'x'}]})
    task = wait(service, service.run(notebook['id'], {'cells': [{'id': cell['id'], 'source': cell['source']} for cell in cells]}))
    assert task['status'] == 'failed' and [cell['status'] for cell in task['cells']] == ['ok', 'error', 'skipped'], 'a failing cell stops the run'
    saved = service.notebook(notebook['id'])['cells']
    assert saved[0]['outputs'][0]['text'].startswith('ran') and saved[1]['outputs'][0]['ename'] == 'NameError' and saved[2]['outputs'] == []

    clients.pop(hub['id'])  # a new tunnel URL or token: the next client is built from the updated record
    updated = service.update_runtime(hub['id'], {'url': 'https://hub2.example.edu/user/ada/', 'token': 'good'})
    assert updated['url'] == 'https://hub2.example.edu/user/ada/' and not updated['connected']
    assert service.delete_runtime(hub['id']) == {'deleted': hub['id']} and len(service.runtimes()) == 1
    with pytest.raises(ValueError):
        service.delete_runtime('local')


def test_training_sets_go_to_the_runtime_and_bad_models_are_refused(tmp_path):
    store = ResearchStore(tmp_path / 'nb.sqlite3')
    dataset = store.save_dataset({'symbol': 'AR', 'interval': '1d', 'rows': ar_rows()}, source='test', kind='history')
    fake = FakeClient()
    service = NotebookService(store, clients=lambda runtime: fake)
    task = wait(service, service.send_training_set('local', {**ml_request(dataset), 'set': 'AR Momentum!'}))
    assert task['status'] == 'succeeded' and task['path'] == f'{KIT_DIR}/ar-momentum' and task['rows'] > 600
    meta = json.loads(fake.files[f'{KIT_DIR}/ar-momentum/meta.json'])
    data = pd.read_csv(io.BytesIO(fake.files[f'{KIT_DIR}/ar-momentum/data.csv']), index_col='date')
    assert meta['features'] == ['r1', 'r2'] and meta['task'] == 'classification' and list(data.columns) == ['r1', 'r2', 'label', 'close']
    assert f'{KIT_DIR}/quanterm_kit.py' in fake.files

    failed = wait(service, service.import_model('local', {'set': 'ar-momentum'}))
    assert failed['status'] == 'failed' and 'qt.save_model' in failed['error']
    fake.files[f'{KIT_DIR}/ar-momentum/model.json'] = json.dumps({'sklearn_version': '0.24.2', 'oos': {'dates': ['2021-01-01'], 'score': [0.5]}}).encode()
    failed = wait(service, service.import_model('local', {'set': 'ar-momentum'}))
    assert failed['status'] == 'failed' and 'scikit-learn 0.24.2' in failed['error']


def test_routes(tmp_path):
    fake = FakeClient()
    app = Flask(__name__)
    app.register_blueprint(notebook_routes(None, NotebookService(ResearchStore(tmp_path / 'nb.sqlite3'), clients=lambda runtime: fake)))
    client = app.test_client()
    catalog = client.get('/v1/notebooks/catalog').get_json()
    assert {item['kind'] for item in catalog['providers']} == {'local', 'colab', 'jupyterhub', 'jupyter'}
    assert 'cloudflared' in next(item for item in catalog['providers'] if item['kind'] == 'colab')['setup']
    created = client.post('/v1/notebooks/runtimes', json={'kind': 'jupyter', 'url': 'https://gpu.example.com', 'token': 'good'})
    assert created.status_code == 201 and 'secret' not in created.get_json()
    assert client.post('/v1/notebooks/runtimes', json={'kind': 'local'}).status_code == 400
    notebook = client.post('/v1/notebooks', json={}).get_json()
    assert notebook['cells'][0]['type'] == 'markdown'
    assert client.put(f"/v1/notebooks/{notebook['id']}", json={'name': 'Renamed'}).get_json()['name'] == 'Renamed'
    exported = client.get(f"/v1/notebooks/{notebook['id']}/ipynb")
    assert exported.headers['Content-Disposition'] == 'attachment; filename="Renamed.ipynb"' and json.loads(exported.data)['nbformat'] == 4
    run = client.post(f"/v1/notebooks/{notebook['id']}/run", json={'cells': [{'id': notebook['cells'][1]['id'], 'source': 'print(1)'}]})
    assert run.status_code == 202
    assert client.get(f"/v1/notebooks/tasks/{run.get_json()['id']}").status_code == 200
    assert client.post('/v1/notebooks/runtimes/local/connect').status_code == 200
    assert client.post('/v1/notebooks/runtimes/local/explode').status_code == 404
    assert client.get('/v1/notebooks/not-an-id').status_code == 404
    assert client.get('/v1/notebooks/runtimes/local/files?path=../etc').status_code == 400


def test_local_runtime_trains_and_imports_a_model_end_to_end(tmp_path):
    pytest.importorskip('jupyter_server')
    pytest.importorskip('ipykernel')
    from quanterm.ml.registry import ModelStore
    from quanterm.notebook.local import LocalServer
    store = ResearchStore(tmp_path / 'nb.sqlite3')
    dataset = store.save_dataset({'symbol': 'AR', 'interval': '1d', 'rows': ar_rows()}, source='test', kind='history')
    service = NotebookService(store, local=LocalServer())
    try:
        assert service.connect('local')['environment']['cpus'] >= 1
        assert wait(service, service.send_training_set('local', ml_request(dataset)))['status'] == 'succeeded'
        code = ('import quanterm_kit as qt\nfrom sklearn.linear_model import LogisticRegression\nX, y, meta = qt.load("ar-momentum")\n'
                'model = LogisticRegression()\noos, folds = qt.cross_validate(model, X, y, meta)\nmodel.fit(X, y)\nqt.save_model(model, meta, oos=oos, folds=folds)')
        notebook = service.create({'cells': [{'type': 'code', 'source': code}]})
        run = wait(service, service.run(notebook['id'], {'cells': [{'id': notebook['cells'][0]['id'], 'source': code}]}))
        assert run['status'] == 'succeeded', run['cells'][0]['outputs']
        imported = wait(service, service.import_model('local', {'set': 'ar-momentum'}))
        assert imported['status'] == 'succeeded', imported['error']
        record = ModelStore(store).get(imported['model_id'])
        assert record['summary']['auc'] > 0.55, 'AR(1) structure survives the trip through the notebook'
        assert len(record['folds']) == 4 and record['model']['type'] == 'external' and record['diagnostics']['signals'] > 0
    finally:
        service.local.stop()
