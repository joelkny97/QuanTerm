"""Notebooks for the ML lab: run cells on the local EDA server or on a remote GPU runtime, send training sets, import models.

Runtimes:
- ``local``: a Jupyter server on this machine for exploratory analysis (CPU, cells stop after a few minutes).
- ``colab``: a Google Colab or Kaggle notebook running Jupyter behind a tunnel (setup cell below), URL + token.
- ``jupyterhub``: a JupyterHub user server, hub URL + user name + API token from the hub's Token page.
- ``jupyter``: any Jupyter server, URL + token (RunPod, Paperspace, Lambda, Vast.ai, SageMaker, your own GPU box).

Tokens are encrypted at rest (``secrets.py``) and never returned. Training sets are built here from the ML lab's
settings and written to the runtime through its file API, so remote runtimes never need to reach QuanTerm.
"""
from __future__ import annotations

import io
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from uuid import uuid4

from quanterm.storage.research import _now, _pack, _unpack
from quanterm.auth.context import carry, owner

from . import secrets
from .jupyter import JupyterClient, JupyterError, normalize_url
from .local import LOCAL

KIT_DIR = 'quanterm_data'
LOCAL_TIMEOUT = float(os.environ.get('QUANTERM_NOTEBOOK_LOCAL_TIMEOUT', 300))
MAX_CELLS = 300
MAX_SOURCE = 200_000
MAX_NOTEBOOK_BYTES = 8_000_000

COLAB_SETUP = '''# Run this cell in a Colab (Runtime → Change runtime type → GPU) or Kaggle notebook, then paste the URL and token into QuanTerm.
!pip -q install "jupyter_server>=2.14,<3" ipykernel
!wget -q -O /tmp/cloudflared https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 && chmod +x /tmp/cloudflared
import re, secrets, subprocess
token = secrets.token_hex(24)
subprocess.Popen(["jupyter", "server", "--no-browser", "--ip=127.0.0.1", "--port=8890", f"--IdentityProvider.token={token}",
                  "--ServerApp.root_dir=/content" if __import__("os").path.isdir("/content") else "--ServerApp.root_dir=/kaggle/working"],
                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
tunnel = subprocess.Popen(["/tmp/cloudflared", "tunnel", "--url", "http://127.0.0.1:8890", "--no-autoupdate"], stderr=subprocess.PIPE, text=True)
for line in tunnel.stderr:
    found = re.search(r"https://[a-z0-9-]+\\.trycloudflare\\.com", line)
    if found:
        print("URL:  ", found.group(0)); print("Token:", token); break
# Keep this notebook open: closing it, or Colab's idle timeout, stops the runtime.'''

PROVIDERS: Dict[str, Dict[str, Any]] = {
    'local': {'label': 'This computer · CPU', 'fields': [], 'purpose': 'eda',
              'help': 'A small Jupyter server next to QuanTerm for exploring data. Cells stop after %d minutes; send heavy training to a GPU runtime.' % (LOCAL_TIMEOUT // 60)},
    'colab': {'label': 'Google Colab or Kaggle', 'fields': ['url', 'token'], 'purpose': 'training', 'setup': COLAB_SETUP,
              'help': 'Open a GPU notebook in Colab or Kaggle, run the setup cell, and paste the URL and token it prints. '
                      'Colab allows this only with paid compute units (Colab Pro or Pay As You Go); free runtimes prohibit remote connections. '
                      'The URL changes each time the runtime restarts.'},
    'jupyterhub': {'label': 'JupyterHub', 'fields': ['url', 'username', 'token'], 'purpose': 'training',
                   'help': 'Your hub address, your user name and an API token from the hub\'s Token page (File → Hub Control Panel → Token). Start your server on the hub first.'},
    'jupyter': {'label': 'Jupyter server (RunPod, Paperspace, Lambda, Vast.ai, SageMaker, own GPU)', 'fields': ['url', 'token'], 'purpose': 'training',
                'help': 'The Jupyter address and token your provider shows for a running instance, e.g. https://<pod>-8888.proxy.runpod.net with its Jupyter password/token.'},
}

STARTER = [
    {'type': 'markdown', 'source': '# Exploratory analysis\nCells run on the selected runtime. On this computer, `quanterm` is importable for data; on a GPU runtime use `quanterm_kit` with a training set sent from QuanTerm.'},
    {'type': 'code', 'source': "import pandas as pd\nfrom quanterm.notebook.data import history, fundamentals\n\nprices = history('AAPL', '2021-01-01')\nprices.tail()"},
    {'type': 'code', 'source': "returns = prices['close'].pct_change().dropna()\nreturns.describe()"},
    {'type': 'code', 'source': "ax = returns.rolling(21).std().mul(252 ** 0.5).plot(title='AAPL 21-day realised volatility', figsize=(9, 3))"},
]


def _slug(value: str) -> str:
    return re.sub(r'[^a-z0-9]+', '-', value.lower()).strip('-')[:60] or 'training-set'


def _cell(raw: Dict[str, Any]) -> Dict[str, Any]:
    kind = raw.get('type', raw.get('cell_type', 'code'))
    if kind not in ('code', 'markdown'):
        kind = 'markdown' if kind == 'raw' else 'code'
    source = raw.get('source', '')
    source = ''.join(source) if isinstance(source, list) else str(source)
    if len(source) > MAX_SOURCE:
        raise ValueError('a cell may hold at most 200,000 characters')
    outputs = raw.get('outputs') if kind == 'code' and isinstance(raw.get('outputs'), list) else []
    return {'id': raw.get('id') if isinstance(raw.get('id'), str) and re.fullmatch(r'[A-Za-z0-9_-]{1,64}', raw['id']) else uuid4().hex[:12],
            'type': kind, 'source': source, 'outputs': outputs[:200], 'execution_count': raw.get('execution_count') if kind == 'code' else None}


def from_ipynb(payload: Any) -> Dict[str, Any]:
    if not isinstance(payload, dict) or not isinstance(payload.get('cells'), list) or payload.get('nbformat', 4) < 4:
        raise ValueError('not a Jupyter notebook (nbformat 4)')
    if len(payload['cells']) > MAX_CELLS:
        raise ValueError(f'notebooks may have at most {MAX_CELLS} cells')
    cells = []
    for raw in payload['cells']:
        cell = _cell(raw)
        for output in cell['outputs']:
            if output.get('output_type') == 'stream' and isinstance(output.get('text'), list):
                output['text'] = ''.join(output['text'])
            for mime, value in list((output.get('data') or {}).items()):
                if isinstance(value, list):
                    output['data'][mime] = ''.join(value)
        cells.append(cell)
    return {'cells': cells, 'name': (payload.get('metadata') or {}).get('quanterm', {}).get('name')}


def to_ipynb(notebook: Dict[str, Any]) -> Dict[str, Any]:
    cells = []
    for cell in notebook['cells']:
        item = {'id': cell['id'], 'cell_type': cell['type'], 'metadata': {}, 'source': cell['source']}
        if cell['type'] == 'code':
            item.update(outputs=cell.get('outputs') or [], execution_count=cell.get('execution_count'))
        cells.append(item)
    return {'nbformat': 4, 'nbformat_minor': 5, 'cells': cells,
            'metadata': {'kernelspec': {'name': 'python3', 'display_name': 'Python 3', 'language': 'python'}, 'language_info': {'name': 'python'},
                         'quanterm': {'name': notebook['name']}}}


class NotebookService:
    def __init__(self, store: Any, *, clients: Optional[Callable[[Dict[str, Any]], JupyterClient]] = None, local: Any = LOCAL, fetch: Optional[Callable] = None) -> None:
        self.store = store
        self.local = local
        self.fetch = fetch
        self._clients = clients
        self._kernels: Dict[str, str] = {}           # runtime id → kernel id
        self._environments: Dict[str, Dict[str, Any]] = {}
        self._locks: Dict[str, threading.Lock] = {}
        self.tasks: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=6)
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS notebook_runtimes (id TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, created_at TEXT NOT NULL, body BLOB NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS notebooks (id TEXT PRIMARY KEY, name TEXT NOT NULL, updated_at TEXT NOT NULL, body BLOB NOT NULL)')
            from quanterm.auth import ownership
            ownership.ensure(store, db, 'notebook_runtimes')
            ownership.ensure(store, db, 'notebooks')

    # Runtimes ---------------------------------------------------------------------------------------
    def catalog(self) -> Dict[str, Any]:
        return {'providers': [{'kind': kind, **spec} for kind, spec in PROVIDERS.items()], 'local_available': self.local.available(), 'local_timeout': LOCAL_TIMEOUT}

    def _public(self, runtime: Dict[str, Any]) -> Dict[str, Any]:
        out = {key: value for key, value in runtime.items() if key != 'secret'}
        out['connected'] = self._slot(runtime['id']) in self._kernels
        out['environment'] = self._environments.get(self._slot(runtime['id']))
        return out

    def _local_record(self) -> Dict[str, Any]:
        return {'id': 'local', 'kind': 'local', 'name': PROVIDERS['local']['label'], 'url': None, 'token_hint': None, 'created_at': None, 'purpose': 'eda'}

    def _runtime(self, key: str) -> Dict[str, Any]:
        if key == 'local':
            return self._local_record()
        with self.store.connect() as db:
            row = db.execute('SELECT body FROM notebook_runtimes WHERE id=? AND owner_id=?', (key, owner())).fetchone()
        if row is None:
            raise KeyError(key)
        return _unpack(row[0])

    def runtimes(self) -> List[Dict[str, Any]]:
        with self.store.connect() as db:
            rows = [_unpack(row[0]) for row in db.execute('SELECT body FROM notebook_runtimes WHERE owner_id=? ORDER BY created_at', (owner(),))]
        return [self._public(item) for item in [self._local_record(), *rows]]

    def add_runtime(self, payload: Any) -> Dict[str, Any]:
        if not isinstance(payload, dict) or payload.get('kind') not in PROVIDERS or payload.get('kind') == 'local':
            raise ValueError('kind must be colab, jupyterhub or jupyter')
        kind = payload['kind']
        url = normalize_url(str(payload.get('url') or ''))
        if kind == 'jupyterhub':
            user = str(payload.get('username') or '').strip()
            if not re.fullmatch(r'[A-Za-z0-9._@+-]{1,100}', user):
                raise ValueError('enter your JupyterHub user name')
            if '/user/' not in url:
                url = f"{url.rstrip('/').removesuffix('/hub')}/user/{user}/"
        token = str(payload.get('token') or '').strip()
        if not token or len(token) > 4096:
            raise ValueError('enter the runtime token')
        name = str(payload.get('name') or '').strip()[:60] or PROVIDERS[kind]['label'].split(' (')[0]
        runtime = {'id': uuid4().hex, 'kind': kind, 'name': name, 'url': url, 'secret': secrets.seal(token), 'token_hint': secrets.hint(token),
                   'created_at': _now(), 'purpose': PROVIDERS[kind]['purpose']}
        server = self.client(runtime).info()  # refuse to save a URL/token pair that does not work
        runtime['server_version'] = server.get('version')
        with self.store.connect() as db:
            db.execute('INSERT INTO notebook_runtimes (id, kind, name, created_at, body, owner_id) VALUES (?,?,?,?,?,?)', (runtime['id'], kind, name, runtime['created_at'], _pack(runtime), owner()))
        return self._public(runtime)

    def update_runtime(self, key: str, payload: Any) -> Dict[str, Any]:
        """New URL and/or token (a Colab tunnel gets a new address on every restart)."""
        runtime = self._runtime(key)
        if key == 'local' or not isinstance(payload, dict):
            raise ValueError('the local runtime has no settings')
        if payload.get('url'):
            runtime['url'] = normalize_url(str(payload['url']))
        if payload.get('token'):
            token = str(payload['token']).strip()
            runtime['secret'], runtime['token_hint'] = secrets.seal(token), secrets.hint(token)
        if payload.get('name'):
            runtime['name'] = str(payload['name']).strip()[:60]
        runtime['server_version'] = self.client(runtime).info().get('version')
        self._kernels.pop(self._slot(key), None)
        self._environments.pop(self._slot(key), None)
        with self.store.connect() as db:
            db.execute('UPDATE notebook_runtimes SET name=?, body=? WHERE id=? AND owner_id=?', (runtime['name'], _pack(runtime), key, owner()))
        return self._public(runtime)

    def delete_runtime(self, key: str) -> Dict[str, Any]:
        if key == 'local':
            raise ValueError('the local runtime cannot be removed')
        runtime = self._runtime(key)
        try:
            self.disconnect(key)
        except (JupyterError, ValueError):
            pass
        with self.store.connect() as db:
            db.execute('DELETE FROM notebook_runtimes WHERE id=? AND owner_id=?', (runtime['id'], owner()))
        return {'deleted': key}

    def client(self, runtime: Dict[str, Any]) -> JupyterClient:
        if self._clients:
            return self._clients(runtime)
        if runtime['kind'] == 'local':
            url, token = self.local.address()
            return JupyterClient(url, token, folder=f'users/{owner()}')  # the local server is shared: each user works in their own folder
        return JupyterClient(runtime['url'], secrets.unseal(runtime.get('secret')))

    def client_for(self, key: str) -> JupyterClient:
        """A client for one of the current user's runtimes by id ('local' or a saved runtime); KeyError if not theirs."""
        return self.client(self._runtime(key))

    @staticmethod
    def _slot(key: str) -> str:
        """Kernel registry key: the local runtime is one server shared by every user, so each user gets their own kernel."""
        return f'{owner()}:{key}' if key == 'local' else key

    def _lock_for(self, key: str) -> threading.Lock:
        key = self._slot(key)
        with self._lock:
            return self._locks.setdefault(key, threading.Lock())

    def kernel(self, key: str) -> str:
        """The runtime's kernel, started (or restarted after the remote end lost it) when needed."""
        runtime = self._runtime(key)
        client = self.client(runtime)
        kernel_id = self._kernels.get(self._slot(key))
        if kernel_id and client.kernel(kernel_id):
            return kernel_id
        kernel_id = client.start_kernel()['id']
        self._kernels[self._slot(key)] = kernel_id
        return kernel_id

    def connect(self, key: str) -> Dict[str, Any]:
        runtime = self._runtime(key)
        client = self.client(runtime)
        kernel_id = self.kernel(key)
        self.upload_kit(key)
        probe = client.execute(kernel_id, f'import sys; sys.path.insert(0, {KIT_DIR!r}) if {KIT_DIR!r} not in sys.path else None\n'
                                          'import json, quanterm_kit\nprint(json.dumps(quanterm_kit.environment()))', timeout=60)
        text = ''.join(output.get('text', '') for output in probe['outputs'] if output.get('output_type') == 'stream')
        try:
            self._environments[self._slot(key)] = json.loads(text.strip().splitlines()[-1])
        except (ValueError, IndexError):
            self._environments[self._slot(key)] = {'note': 'could not read the runtime environment'}
        return self._public(runtime)

    def disconnect(self, key: str) -> Dict[str, Any]:
        runtime = self._runtime(key)
        kernel_id = self._kernels.pop(self._slot(key), None)
        self._environments.pop(self._slot(key), None)
        if kernel_id:
            self.client(runtime).shutdown(kernel_id)
        return self._public(runtime)

    def interrupt(self, key: str) -> Dict[str, Any]:
        kernel_id = self._kernels.get(self._slot(key))
        if kernel_id:
            self.client(self._runtime(key)).interrupt(kernel_id)
        for task in self.tasks.values():
            if task.get('runtime_id') == key and task.get('owner_id') == owner() and task['status'] in ('queued', 'running'):
                task['stop'] = True
        return {'interrupted': bool(kernel_id)}

    def restart(self, key: str) -> Dict[str, Any]:
        kernel_id = self._kernels.get(self._slot(key))
        if not kernel_id:
            return self.connect(key)
        self.client(self._runtime(key)).restart(kernel_id)
        return self.connect(key)

    def files(self, key: str, path: str = KIT_DIR) -> List[Dict[str, Any]]:
        if '..' in path.split('/'):
            raise ValueError('invalid path')
        try:
            return self.client(self._runtime(key)).listing(path)
        except KeyError:
            return []

    def upload_kit(self, key: str) -> None:
        client = self.client(self._runtime(key))
        client.put_file(f'{KIT_DIR}/quanterm_kit.py', (Path(__file__).parent / 'kit.py').read_bytes())

    # Notebooks --------------------------------------------------------------------------------------
    def notebooks(self) -> List[Dict[str, Any]]:
        with self.store.connect() as db:
            rows = [_unpack(row[0]) for row in db.execute('SELECT body FROM notebooks WHERE owner_id=? ORDER BY updated_at DESC LIMIT 200', (owner(),))]
        return [{'id': item['id'], 'name': item['name'], 'runtime_id': item.get('runtime_id', 'local'), 'updated_at': item['updated_at'], 'cells': len(item['cells'])} for item in rows]

    def notebook(self, key: str) -> Dict[str, Any]:
        with self.store.connect() as db:
            row = db.execute('SELECT body FROM notebooks WHERE id=? AND owner_id=?', (key, owner())).fetchone()
        if row is None:
            raise KeyError(key)
        return _unpack(row[0])

    def _write(self, notebook: Dict[str, Any], *, insert: bool = False) -> Dict[str, Any]:
        notebook['updated_at'] = _now()
        packed = _pack(notebook)
        if len(packed) > MAX_NOTEBOOK_BYTES:
            raise ValueError('the notebook is too large to save; clear some outputs')
        with self.store.connect() as db:
            if insert:
                db.execute('INSERT INTO notebooks (id, name, updated_at, body, owner_id) VALUES (?,?,?,?,?)', (notebook['id'], notebook['name'], notebook['updated_at'], packed, owner()))
            else:
                db.execute('UPDATE notebooks SET name=?, updated_at=?, body=? WHERE id=? AND owner_id=?', (notebook['name'], notebook['updated_at'], packed, notebook['id'], owner()))
        return notebook

    def create(self, payload: Any) -> Dict[str, Any]:
        payload = payload if isinstance(payload, dict) else {}
        imported = from_ipynb(payload['ipynb']) if payload.get('ipynb') is not None else None
        name = str(payload.get('name') or (imported or {}).get('name') or 'Untitled notebook').strip()[:80]
        runtime = payload.get('runtime_id') or 'local'
        self._runtime(runtime)
        cells = imported['cells'] if imported else [_cell(cell) for cell in (payload.get('cells') or STARTER)]
        return self._write({'id': uuid4().hex, 'name': name, 'runtime_id': runtime, 'cells': cells, 'created_at': _now()}, insert=True)

    def save(self, key: str, payload: Any) -> Dict[str, Any]:
        notebook = self.notebook(key)
        if not isinstance(payload, dict):
            raise ValueError('send a JSON object')
        if 'name' in payload:
            notebook['name'] = str(payload['name']).strip()[:80] or notebook['name']
        if 'runtime_id' in payload:
            self._runtime(str(payload['runtime_id']))
            notebook['runtime_id'] = str(payload['runtime_id'])
        if payload.get('clear_outputs'):
            for cell in notebook['cells']:
                cell['outputs'], cell['execution_count'] = [], None
        if 'cells' in payload:
            if not isinstance(payload['cells'], list) or len(payload['cells']) > MAX_CELLS:
                raise ValueError(f'notebooks may have at most {MAX_CELLS} cells')
            # The editor sends sources only; outputs stay with their cell (they come from runs, and plots would overflow the proxy limit).
            previous = {cell['id']: cell for cell in notebook['cells']}
            cells = []
            for raw in payload['cells']:
                if not isinstance(raw, dict):
                    continue
                cell = _cell(raw)
                if 'outputs' not in raw and cell['id'] in previous and cell['type'] == 'code':
                    cell['outputs'], cell['execution_count'] = previous[cell['id']]['outputs'], previous[cell['id']]['execution_count']
                cells.append(cell)
            notebook['cells'] = cells
        return self._write(notebook)

    def delete(self, key: str) -> Dict[str, Any]:
        self.notebook(key)
        with self.store.connect() as db:
            db.execute('DELETE FROM notebooks WHERE id=? AND owner_id=?', (key, owner()))
        return {'deleted': key}

    # Background tasks: cell runs, training-set uploads, model imports ------------------------------
    def _task(self, kind: str, runtime_id: str, **fields: Any) -> Dict[str, Any]:
        task = {'id': uuid4().hex, 'kind': kind, 'runtime_id': runtime_id, 'status': 'queued', 'created_at': _now(), 'finished_at': None, 'error': None, 'stop': False,
                'owner_id': owner(), **fields}
        with self._lock:
            self.tasks[task['id']] = task
            for old in sorted(self.tasks.values(), key=lambda item: item['created_at'])[:-200]:
                if old['status'] not in ('queued', 'running'):
                    self.tasks.pop(old['id'], None)
        return task

    def task(self, key: str) -> Dict[str, Any]:
        task = self.tasks[key]
        if task.get('owner_id') != owner():
            raise KeyError(key)
        return {k: v for k, v in task.items() if k not in ('stop', 'owner_id')}

    def _finish(self, task: Dict[str, Any], status: str, error: Optional[str] = None) -> None:
        task['status'], task['finished_at'] = status, _now()
        if error:
            task['error'] = error[:2000]

    def run(self, key: str, payload: Any) -> Dict[str, Any]:
        """Runs cells in order on the notebook's runtime: {'cells': [{'id', 'source'}...]} (the editor's current text)."""
        notebook = self.notebook(key)
        cells = payload.get('cells') if isinstance(payload, dict) else None
        if not isinstance(cells, list) or not 1 <= len(cells) <= MAX_CELLS:
            raise ValueError('choose at least one cell to run')
        known = {cell['id'] for cell in notebook['cells']}
        plan = [{'id': str(cell.get('id')), 'source': str(cell.get('source', ''))[:MAX_SOURCE]} for cell in cells if isinstance(cell, dict)]
        if any(cell['id'] not in known for cell in plan):
            raise ValueError('save the notebook before running new cells')
        runtime = notebook.get('runtime_id', 'local')
        task = self._task('run', runtime, notebook_id=key, cells=[{'id': cell['id'], 'status': 'queued', 'outputs': [], 'execution_count': None} for cell in plan])
        self._pool.submit(carry(self._run), task, runtime, plan)
        return self.task(task['id'])

    def _run(self, task: Dict[str, Any], runtime_id: str, plan: List[Dict[str, Any]]) -> None:
        with self._lock_for(runtime_id):  # one cell at a time per kernel
            task['status'] = 'running'
            try:
                runtime = self._runtime(runtime_id)
                client = self.client(runtime)
                kernel_id = self.kernel(runtime_id)
                timeout = LOCAL_TIMEOUT if runtime['kind'] == 'local' else None
                for index, cell in enumerate(plan):
                    state = task['cells'][index]
                    if task['stop']:
                        state['status'] = 'skipped'
                        continue
                    state['status'] = 'running'

                    def progress(outputs: List[Dict[str, Any]], count: Optional[int], state: Dict[str, Any] = state) -> None:
                        state['outputs'], state['execution_count'] = [dict(item) for item in outputs], count
                    result = client.execute(kernel_id, cell['source'], on_output=progress, timeout=timeout, stop=lambda: task['stop'])
                    state.update(status=result['status'], outputs=result['outputs'], execution_count=result['execution_count'])
                    if result['status'] != 'ok':
                        task['stop'] = True
                self._store_outputs(task)
                failed = any(cell['status'] in ('error', 'interrupted') for cell in task['cells'])
                self._finish(task, 'failed' if failed else 'succeeded')
            except Exception as exc:  # network, protocol and runtime errors all end the run with a message
                if isinstance(exc, JupyterError):
                    self._kernels.pop(self._slot(runtime_id), None)
                for cell in task['cells']:
                    if cell['status'] in ('queued', 'running'):
                        cell['status'] = 'skipped'
                self._finish(task, 'failed', str(exc) if isinstance(exc, (JupyterError, KeyError, ValueError, RuntimeError)) else f'{type(exc).__name__}: {exc}')

    def _store_outputs(self, task: Dict[str, Any]) -> None:
        try:
            notebook = self.notebook(task['notebook_id'])
        except KeyError:
            return
        results = {cell['id']: cell for cell in task['cells'] if cell['status'] not in ('queued', 'skipped')}
        for cell in notebook['cells']:
            if cell['id'] in results:
                cell['outputs'], cell['execution_count'] = results[cell['id']]['outputs'], results[cell['id']]['execution_count']
        try:
            self._write(notebook)
        except ValueError:
            pass

    # Training sets and models -----------------------------------------------------------------------
    def send_training_set(self, runtime_id: str, payload: Any) -> Dict[str, Any]:
        from quanterm.ml import train as ml_train
        self._runtime(runtime_id)
        request = ml_train.validate_request(payload)
        name = _slug(str(payload.get('set') or request['name']))
        task = self._task('training_set', runtime_id, set=name, rows=None, path=f'{KIT_DIR}/{name}')
        self._pool.submit(carry(self._send), task, runtime_id, request, name)
        return self.task(task['id'])

    def _send(self, task: Dict[str, Any], runtime_id: str, request: Dict[str, Any], name: str) -> None:
        from quanterm.ml import train as ml_train
        task['status'] = 'running'
        try:
            prepared = ml_train.training_data(request, store=self.store, fetch=self.fetch)
            data = prepared['data'].rename(columns={'__label': 'label'})
            data['close'] = prepared['frame']['close'].reindex(data.index)
            data.index = data.index.strftime('%Y-%m-%d')
            data.index.name = 'date'
            csv = io.StringIO()
            data.to_csv(csv)
            meta = {'set': name, 'name': request['name'], 'task': request['task'], 'features': request['features'], 'label': request['label'],
                    'threshold': request['threshold'], 'validation': request['validation'], 'model': request['model'], 'pipeline': request['pipeline'],
                    'instruments': request['instruments'], 'symbol': request['instruments'][0]['symbol'], 'rows': int(len(data)),
                    'start': data.index[0], 'end': data.index[-1], 'created_at': _now(), 'sources': prepared['sources']}
            client = self.client(self._runtime(runtime_id))
            client.put_file(f'{KIT_DIR}/{name}/data.csv', csv.getvalue().encode())
            client.put_file(f'{KIT_DIR}/{name}/meta.json', json.dumps(meta, indent=2, default=str).encode())
            self.upload_kit(runtime_id)
            task['rows'] = meta['rows']
            self._finish(task, 'succeeded')
        except Exception as exc:  # data, network and runtime errors all end the task with a message
            self._finish(task, 'failed', f'{type(exc).__name__}: {exc}' if not isinstance(exc, (ValueError, JupyterError)) else str(exc))

    def import_model(self, runtime_id: str, payload: Any) -> Dict[str, Any]:
        name = _slug(str((payload or {}).get('set') or ''))
        if not (payload or {}).get('set'):
            raise ValueError('choose the training set the model was saved into')
        self._runtime(runtime_id)
        task = self._task('import_model', runtime_id, set=name, model_id=None)
        self._pool.submit(carry(self._import), task, runtime_id, name)
        return self.task(task['id'])

    def _import(self, task: Dict[str, Any], runtime_id: str, name: str) -> None:
        task['status'] = 'running'
        try:
            task['model_id'] = self.register_model(self.client(self._runtime(runtime_id)), name, runtime_id)
            self._finish(task, 'succeeded')
        except Exception as exc:
            self._finish(task, 'failed', str(exc) if isinstance(exc, (ValueError, JupyterError, KeyError)) else f'{type(exc).__name__}: {exc}')

    def register_model(self, client: JupyterClient, name: str, runtime_id: str) -> str:
        """Loads model.joblib from the runtime, checks it against the training set and registers it with out-of-sample diagnostics."""
        import hashlib
        import joblib
        import numpy as np
        import pandas as pd
        from quanterm.ml import train as ml_train
        from quanterm.ml.registry import ModelStore, _path, _sklearn_version
        from quanterm.research.diagnostics import clean
        try:
            meta = json.loads(client.get_file(f'{KIT_DIR}/{name}/meta.json'))
            saved = json.loads(client.get_file(f'{KIT_DIR}/{name}/model.json'))
        except KeyError as exc:
            raise ValueError(f'no saved model in {KIT_DIR}/{name}; run qt.save_model(model, meta, oos=oos, folds=folds) in the notebook first') from exc
        version, local = saved.get('sklearn_version'), _sklearn_version()
        if version and version.split('.')[:2] != local.split('.')[:2]:
            raise ValueError(f'the model was saved with scikit-learn {version}; QuanTerm runs {local}. In the notebook run: pip install "scikit-learn=={local}", retrain and save again.')
        if not saved.get('oos') or not saved['oos'].get('dates'):
            raise ValueError('save the model with its out-of-sample scores: oos, folds = qt.cross_validate(model, X, y, meta); qt.save_model(model, meta, oos=oos, folds=folds)')
        blob = client.get_file(f'{KIT_DIR}/{name}/model.joblib')
        try:
            estimator = joblib.load(io.BytesIO(blob))
        except ModuleNotFoundError as exc:
            raise ValueError(f'the model needs the {exc.name} package, which QuanTerm does not have; install it on the QuanTerm server or use a scikit-learn model') from exc
        task = meta['task']
        if not hasattr(estimator, 'predict') or (task == 'classification' and not hasattr(estimator, 'predict_proba')):
            raise ValueError('the model needs predict (and predict_proba for classification)')
        expected = len(meta['features'])
        if getattr(estimator, 'n_features_in_', expected) != expected:
            raise ValueError(f'the model expects {estimator.n_features_in_} inputs but the training set has {expected} features')

        # Evaluate the notebook's out-of-sample scores against QuanTerm's own labels and prices.
        csv = pd.read_csv(io.BytesIO(client.get_file(f'{KIT_DIR}/{name}/data.csv')), index_col='date', parse_dates=['date'])
        tested = pd.Series(saved['oos']['score'], index=pd.to_datetime(saved['oos']['dates']), dtype=float).dropna()
        tested = tested[tested.index.isin(csv.index)]
        if len(tested) < 20:
            raise ValueError('fewer than 20 out-of-sample scores match the training set dates')
        evaluated = ml_train.evaluate_oos(task, float(meta['threshold']), tested, csv['label'], csv['close'])
        sample = csv[meta['features']].iloc[-5:].to_numpy()
        score = estimator.predict_proba(sample)[:, 1] if task == 'classification' else estimator.predict(sample)
        if not np.all(np.isfinite(score)):
            raise ValueError('the model returned non-finite scores on the training data')
        folds = [{key: clean(value) if isinstance(value, float) else value for key, value in fold.items()} for fold in saved.get('folds') or []]
        keys = ('auc', 'accuracy', 'precision') if task == 'classification' else ('rank_ic', 'r2', 'mae')
        summary = {key: clean(float(np.nanmean([fold[key] for fold in folds if fold.get(key) is not None]))) if any(fold.get(key) is not None for fold in folds) else None for key in keys}
        runtime = self._runtime(runtime_id)
        record_meta = {'name': str(saved.get('name') or meta['name'])[:80], 'symbol': meta['symbol'], 'task': task,
                       'model': {'type': 'external', 'params': {'class': saved.get('model_class'), 'runtime': runtime['name']}},
                       'label': meta['label'], 'pipeline': meta['pipeline'], 'features': meta['features'], 'threshold': float(meta['threshold']),
                       'validation': meta['validation'], 'instruments': meta['instruments'], 'train_start': meta['start'], 'train_end': meta['end'],
                       'rows': int(meta['rows']), 'summary': summary, 'notes': saved.get('notes') or '', 'trained_on': runtime['name']}
        # Re-save with QuanTerm's registry format so predict_latest and model strategies work unchanged.
        key = uuid4().hex
        record = {**record_meta, 'id': key, 'created_at': _now(), 'sklearn_version': local}
        path = _path(key)
        joblib.dump({'estimator': estimator, 'meta': record}, path, compress=3)
        record['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
        record['size_bytes'] = path.stat().st_size
        ModelStore(self.store).register({**record, 'folds': folds, 'importance': [], **evaluated, 'sources': meta.get('sources') or {}})
        return key
