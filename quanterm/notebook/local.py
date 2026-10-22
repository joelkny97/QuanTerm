"""The local notebook server: a small Jupyter server on this machine for exploratory analysis.

In Docker it is the ``notebook`` service (``QUANTERM_JUPYTER_URL`` and ``QUANTERM_JUPYTER_TOKEN``). Elsewhere the API
starts one on demand, bound to 127.0.0.1 with a random token, working in ``artifacts/notebooks/work`` and limited
to a few CPU threads. Heavy training belongs on a remote GPU runtime.
"""
from __future__ import annotations

import atexit
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
THREADS = '2'


def work_dir() -> Path:
    path = Path(os.environ.get('QUANTERM_NOTEBOOK_DIR') or ROOT / 'artifacts' / 'notebooks' / 'work')
    path.mkdir(parents=True, exist_ok=True)
    return path


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


class LocalServer:
    def __init__(self) -> None:
        self._process: Optional[subprocess.Popen] = None
        self._address: Optional[Tuple[str, str]] = None
        self._lock = threading.Lock()

    def available(self) -> bool:
        if os.environ.get('QUANTERM_JUPYTER_URL'):
            return True
        try:
            import ipykernel  # noqa: F401
            import jupyter_server  # noqa: F401
        except ImportError:
            return False
        return True

    def address(self) -> Tuple[str, str]:
        """(url, token), starting the server when needed."""
        if os.environ.get('QUANTERM_JUPYTER_URL'):
            return os.environ['QUANTERM_JUPYTER_URL'], os.environ.get('QUANTERM_JUPYTER_TOKEN', '')
        with self._lock:
            if self._process is not None and self._process.poll() is None and self._address:
                return self._address
            if not self.available():
                raise RuntimeError("the local notebook server needs Jupyter: pip install '.[notebook]'")
            port, token = _free_port(), secrets.token_hex(24)
            env = {**os.environ, 'PYTHONPATH': os.pathsep.join(filter(None, [str(ROOT), os.environ.get('PYTHONPATH')])),
                   'OMP_NUM_THREADS': THREADS, 'OPENBLAS_NUM_THREADS': THREADS, 'MKL_NUM_THREADS': THREADS, 'NUMEXPR_MAX_THREADS': THREADS,
                   'QUANTERM_NOTEBOOK_RUNTIME': 'local', 'JUPYTER_PLATFORM_DIRS': '1'}
            self._process = subprocess.Popen(
                [sys.executable, '-m', 'jupyter_server', '--no-browser', f'--ServerApp.port={port}', '--ServerApp.ip=127.0.0.1',
                 f'--IdentityProvider.token={token}', f'--ServerApp.root_dir={work_dir()}', '--ServerApp.port_retries=0',
                 '--MappingKernelManager.cull_idle_timeout=7200', '--MappingKernelManager.cull_interval=600'],
                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            url = f'http://127.0.0.1:{port}/'
            from .jupyter import JupyterClient, JupyterError
            client = JupyterClient(url, token, timeout=2)
            for _ in range(60):
                if self._process.poll() is not None:
                    raise RuntimeError('the local notebook server stopped while starting')
                try:
                    client.info()
                    break
                except JupyterError:
                    time.sleep(0.25)
            else:
                self.stop()
                raise RuntimeError('the local notebook server did not start within 15 seconds')
            self._address = (url, token)
            return self._address

    def stop(self) -> None:
        process, self._process, self._address = self._process, None, None
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(5)
            except subprocess.TimeoutExpired:
                process.kill()


LOCAL = LocalServer()
atexit.register(LOCAL.stop)
