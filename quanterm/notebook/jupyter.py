"""A small client for the Jupyter Server protocol: REST for kernels and files, the kernel websocket for running code.

It talks to any Jupyter server, wherever it runs: the local EDA server, a Colab or Kaggle runtime behind a
tunnel, a JupyterHub user server or a rented GPU box. Every request carries ``Authorization: token …``.
"""
from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional
from uuid import uuid4

MAX_TEXT = 200_000        # characters of one text output kept
MAX_IMAGE = 3_000_000     # base64 characters of one image kept
MAX_OUTPUTS = 200
MAX_FILE = 200 * 1024 * 1024
KEPT_MIME = ('text/plain', 'text/html', 'text/markdown', 'image/png', 'image/jpeg', 'image/svg+xml', 'application/json')


class JupyterError(RuntimeError):
    pass


class JupyterAuthError(JupyterError):
    pass


def normalize_url(url: str) -> str:
    parsed = urllib.parse.urlparse((url or '').strip())
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        raise ValueError('the server URL must start with http:// or https://')
    query = urllib.parse.parse_qs(parsed.query)
    if query.get('token'):
        raise ValueError('put the token in the token field, not in the URL')
    path = parsed.path.split('/lab')[0].split('/tree')[0].rstrip('/') + '/'
    return urllib.parse.urlunparse((parsed.scheme, parsed.netloc, path, '', '', ''))


def _clip(text: str, limit: int = MAX_TEXT) -> str:
    return text if len(text) <= limit else text[:limit] + f'\n… [{len(text) - limit:,} more characters not shown]'


def _bundle(data: Dict[str, Any]) -> Dict[str, Any]:
    out = {}
    for mime in KEPT_MIME:
        if mime not in data:
            continue
        value = data[mime]
        if mime.startswith('image/') and mime != 'image/svg+xml':
            if isinstance(value, str) and len(value) <= MAX_IMAGE:
                out[mime] = value
        elif mime == 'application/json':
            out[mime] = value
        else:
            out[mime] = _clip(''.join(value) if isinstance(value, list) else str(value))
    return out


def add_output(outputs: List[Dict[str, Any]], message: Dict[str, Any]) -> Optional[int]:
    """Appends one iopub message to nbformat-style outputs; returns the execution count when the message carries one."""
    kind, content = message['header']['msg_type'], message.get('content') or {}
    if kind == 'stream':
        text = content.get('text', '')
        if outputs and outputs[-1].get('output_type') == 'stream' and outputs[-1].get('name') == content.get('name'):
            outputs[-1]['text'] = _clip(outputs[-1]['text'] + text)
        elif len(outputs) < MAX_OUTPUTS:
            outputs.append({'output_type': 'stream', 'name': content.get('name', 'stdout'), 'text': _clip(text)})
    elif kind in ('execute_result', 'display_data') and len(outputs) < MAX_OUTPUTS:
        item = {'output_type': kind, 'data': _bundle(content.get('data') or {}), 'metadata': {}}
        if kind == 'execute_result':
            item['execution_count'] = content.get('execution_count')
        outputs.append(item)
    elif kind == 'error':
        outputs.append({'output_type': 'error', 'ename': content.get('ename', 'Error'), 'evalue': _clip(str(content.get('evalue', '')), 5000),
                        'traceback': [_clip(line, 20_000) for line in (content.get('traceback') or [])[:60]]})
    elif kind == 'clear_output':
        outputs.clear()
    elif kind == 'execute_input':
        return content.get('execution_count')
    return None


class JupyterClient:
    def __init__(self, url: str, token: str = '', *, timeout: float = 20, opener: Optional[Callable[..., Any]] = None, connect: Optional[Callable[..., Any]] = None,
                 folder: str = '') -> None:
        self.url = normalize_url(url)
        self.folder = folder.strip('/')  # a per-user folder on a shared server: files and the kernel's working directory live under it
        self.token = token or ''
        self.timeout = timeout
        self._open = opener or urllib.request.urlopen
        self._connect = connect

    def _headers(self) -> Dict[str, str]:
        return {'Authorization': f'token {self.token}'} if self.token else {}

    def request(self, method: str, path: str, body: Any = None, *, timeout: Optional[float] = None) -> Any:
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.url + path.lstrip('/'), data=data, method=method,
                                         headers={**self._headers(), 'Content-Type': 'application/json', 'Accept': 'application/json'})
        try:
            with self._open(request, timeout=timeout or self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise JupyterAuthError('the server rejected the token (HTTP %d); copy a fresh one from the runtime' % exc.code) from exc
            if exc.code == 404:
                raise KeyError(path) from exc
            detail = exc.read()[:300].decode('utf-8', 'replace')
            raise JupyterError(f'the Jupyter server answered HTTP {exc.code}: {detail}') from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise JupyterError(f'cannot reach the Jupyter server at {self.url} ({getattr(exc, "reason", exc)}); is the runtime still running?') from exc
        if not raw:
            return None
        try:
            return json.loads(raw)
        except ValueError as exc:
            raise JupyterError('that URL did not answer like a Jupyter server; use the server root, e.g. https://…trycloudflare.com/') from exc

    # Server and kernels -------------------------------------------------------------------------
    def info(self) -> Dict[str, Any]:
        found = self.request('GET', 'api')
        if not isinstance(found, dict) or 'version' not in found:
            raise JupyterError('that URL did not answer like a Jupyter server')
        self.request('GET', 'api/kernels')  # /api is public; this one proves the token works
        return found

    def kernelspecs(self) -> Dict[str, Any]:
        return self.request('GET', 'api/kernelspecs')

    def start_kernel(self, name: Optional[str] = None) -> Dict[str, Any]:
        # path starts the kernel in that folder of the server's root ('' = the root; without it, the server process's own cwd).
        if self.folder:
            self._directory(self.folder)
        return self.request('POST', 'api/kernels', {'path': self.folder, **({'name': name} if name else {})}, timeout=60)

    def kernel(self, kernel_id: str) -> Optional[Dict[str, Any]]:
        try:
            return self.request('GET', f'api/kernels/{kernel_id}')
        except KeyError:
            return None

    def interrupt(self, kernel_id: str) -> None:
        self.request('POST', f'api/kernels/{kernel_id}/interrupt')

    def restart(self, kernel_id: str) -> Dict[str, Any]:
        return self.request('POST', f'api/kernels/{kernel_id}/restart', timeout=60)

    def shutdown(self, kernel_id: str) -> None:
        try:
            self.request('DELETE', f'api/kernels/{kernel_id}')
        except KeyError:
            pass

    # Files ------------------------------------------------------------------------------------------
    def _directory(self, path: str) -> None:
        parts = [part for part in path.split('/') if part]
        for index in range(1, len(parts) + 1):
            folder = '/'.join(parts[:index])
            try:
                self.request('GET', f'api/contents/{urllib.parse.quote(folder)}?content=0')
            except KeyError:
                self.request('PUT', f'api/contents/{urllib.parse.quote(folder)}', {'type': 'directory'})

    def _in(self, path: str) -> str:
        return f'{self.folder}/{path}'.strip('/') if self.folder else path

    def put_file(self, path: str, data: bytes) -> Dict[str, Any]:
        path = self._in(path)
        folder = path.rsplit('/', 1)[0] if '/' in path else ''
        if folder:
            self._directory(folder)
        return self.request('PUT', f'api/contents/{urllib.parse.quote(path)}',
                            {'type': 'file', 'format': 'base64', 'content': base64.b64encode(data).decode()}, timeout=300)

    def get_file(self, path: str) -> bytes:
        path = self._in(path)
        meta = self.request('GET', f'api/contents/{urllib.parse.quote(path)}?content=0')
        if meta.get('type') != 'file':
            raise ValueError(f'{path} is a {meta.get("type")}, not a file')
        if (meta.get('size') or 0) > MAX_FILE:
            raise ValueError(f'{path} is larger than {MAX_FILE // 1024 // 1024} MB')
        found = self.request('GET', f'api/contents/{urllib.parse.quote(path)}?content=1&format=base64&type=file', timeout=300)
        return base64.b64decode(found['content'])

    def listing(self, path: str = '') -> List[Dict[str, Any]]:
        path = self._in(path)
        found = self.request('GET', f'api/contents/{urllib.parse.quote(path)}?content=1')
        return [{'name': item['name'], 'path': item['path'], 'type': item['type'], 'size': item.get('size'), 'last_modified': item.get('last_modified')}
                for item in found.get('content') or []]

    # Running code -----------------------------------------------------------------------------------
    def channels_url(self, kernel_id: str) -> str:
        parsed = urllib.parse.urlparse(self.url)
        scheme = 'wss' if parsed.scheme == 'https' else 'ws'
        return urllib.parse.urlunparse((scheme, parsed.netloc, f'{parsed.path}api/kernels/{kernel_id}/channels', '', f'session_id={uuid4().hex}', ''))

    def execute(self, kernel_id: str, code: str, *, on_output: Callable[[List[Dict[str, Any]], Optional[int]], None] = lambda *_: None,
                timeout: Optional[float] = None, stop: Callable[[], bool] = lambda: False) -> Dict[str, Any]:
        """Runs ``code`` and streams outputs to ``on_output``; returns {'status', 'execution_count', 'outputs'}.

        ``timeout`` (seconds) and ``stop()`` interrupt the kernel; the cell then ends with a KeyboardInterrupt error.
        """
        connect = self._connect
        if connect is None:
            from websockets.sync.client import connect
        msg_id = uuid4().hex
        request = {'header': {'msg_id': msg_id, 'username': 'quanterm', 'session': uuid4().hex, 'msg_type': 'execute_request', 'version': '5.3',
                              'date': time.strftime('%Y-%m-%dT%H:%M:%S.000000Z', time.gmtime())},
                   'parent_header': {}, 'metadata': {}, 'channel': 'shell', 'buffers': [],
                   'content': {'code': code, 'silent': False, 'store_history': True, 'user_expressions': {}, 'allow_stdin': False, 'stop_on_error': True}}
        outputs: List[Dict[str, Any]] = []
        count, status, idle, replied, interrupted = None, 'ok', False, False, False
        started = time.monotonic()
        try:
            socket = connect(self.channels_url(kernel_id), additional_headers=self._headers(), open_timeout=self.timeout, max_size=64 * 1024 * 1024)
        except Exception as exc:  # websockets raises several types; all mean the same to the user
            if '401' in str(exc) or '403' in str(exc):
                raise JupyterAuthError('the server rejected the token when opening the kernel connection') from exc
            raise JupyterError(f'cannot open the kernel connection: {exc}') from exc
        with socket:
            socket.send(json.dumps(request))
            while not (idle and replied):
                if not interrupted and (stop() or (timeout and time.monotonic() - started > timeout)):
                    interrupted = True
                    try:
                        self.interrupt(kernel_id)
                    except JupyterError:
                        pass
                    if timeout and time.monotonic() - started > timeout:
                        outputs.append({'output_type': 'error', 'ename': 'TimeoutError', 'evalue': f'stopped after {int(timeout)} seconds on this runtime', 'traceback': []})
                try:
                    raw = socket.recv(timeout=1.0)
                except TimeoutError:
                    if interrupted and time.monotonic() - started > (timeout or 0) + 60:
                        status = 'error'
                        break
                    continue
                if isinstance(raw, bytes):  # binary frames carry buffers (widgets); not shown
                    continue
                message = json.loads(raw)
                if (message.get('parent_header') or {}).get('msg_id') != msg_id:
                    continue
                kind = message['header']['msg_type']
                if kind == 'status' and message['content'].get('execution_state') == 'idle':
                    idle = True
                elif kind == 'execute_reply':
                    replied = True
                    status = message['content'].get('status', 'ok')
                    count = message['content'].get('execution_count', count)
                else:
                    found = add_output(outputs, message)
                    count = found if found is not None else count
                    if kind in ('stream', 'execute_result', 'display_data', 'error', 'clear_output'):
                        on_output(outputs, count)
        return {'status': 'interrupted' if interrupted and status != 'ok' else status, 'execution_count': count, 'outputs': outputs}
