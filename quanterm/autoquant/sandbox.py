"""Per-run research sandboxes on QuanTerm's existing Jupyter runtimes.

A ``Sandbox`` is one kernel started in the run's own folder (``autoquant/<run_id>/``) on a
runtime the submitting user owns: the local notebook server (the ``notebook`` service in
Docker) or any saved remote runtime (Colab/Kaggle, JupyterHub, RunPod, …). Files move
through the Jupyter contents API, so it works the same for every runtime and remote GPUs
never need to reach QuanTerm — the same design as the ML lab's training sets.

Data crosses the boundary only through the run's ``ArtifactStore``: ``push`` copies an
artifact into the sandbox folder and ``pull`` registers a sandbox file as a new, validated,
checksummed artifact. Cell output is clipped before it is recorded.

Isolation is organisational, not a security boundary: kernel code can read anything the
Jupyter server's OS user can. Real isolation comes from the runtime itself (the 2-CPU,
4 GB ``notebook`` container, or a remote machine).
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Any, Callable, Dict, Iterator, List, Optional

from .artifacts import ArtifactHandle, ArtifactStore, kind_from_filename

MAX_OUTPUT_CHARS = 4000


class SandboxError(RuntimeError):
    """The sandbox could not be acquired or a cell failed in a way the caller asked to treat as fatal."""


def _clip(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    return text if len(text) <= limit else text[:limit] + f'… [{len(text) - limit} characters omitted]'


class Sandbox:
    def __init__(self, client: Any, run_id: str, artifacts: ArtifactStore, *, cell_timeout: float) -> None:
        self.client = client
        self.run_id = run_id
        self.artifacts = artifacts
        self.cell_timeout = cell_timeout
        self.kernel_id: Optional[str] = None
        self.cells = 0

    def open(self) -> 'Sandbox':
        if self.kernel_id is None:
            self.kernel_id = self.client.start_kernel()['id']
        return self

    def execute(self, code: str, *, timeout: Optional[float] = None, stop: Callable[[], bool] = lambda: False, check: bool = False) -> Dict[str, Any]:
        """Run ``code`` in the run's kernel: {'status', 'stdout', 'stderr', 'result', 'error'} with text clipped.

        Warnings and logging land in ``stderr``, never in ``stdout``. ``check=True`` raises
        SandboxError when the cell does not finish with status ``ok``.
        """
        self.open()
        raw = self.client.execute(self.kernel_id, code, timeout=timeout or self.cell_timeout, stop=stop)
        self.cells += 1
        stdout: List[str] = []
        stderr: List[str] = []
        result: List[str] = []
        error: Optional[str] = None
        for output in raw.get('outputs', []):
            kind = output.get('output_type')
            if kind == 'stream':
                (stderr if output.get('name') == 'stderr' else stdout).append(output.get('text', ''))
            elif kind in ('execute_result', 'display_data'):
                result.append(str((output.get('data') or {}).get('text/plain', '')))
            elif kind == 'error':
                error = f"{output.get('ename', 'Error')}: {output.get('evalue', '')}"
        outcome = {'status': raw.get('status', 'error'), 'stdout': _clip(''.join(stdout)), 'stderr': _clip(''.join(stderr)),
                   'result': _clip('\n'.join(result)), 'error': _clip(error) if error else None}
        if check and outcome['status'] != 'ok':
            raise SandboxError(f"sandbox cell {outcome['status']}: {outcome['error'] or 'no error message'}")
        return outcome

    def push(self, ref: Any, path: Optional[str] = None) -> str:
        """Copy an artifact into the sandbox folder; returns the path relative to the kernel's working directory."""
        handle = self.artifacts.get(ref)
        target = path or handle.file
        self.client.put_file(target, self.artifacts.read_bytes(handle))
        return target

    def pull(self, path: str, name: Optional[str] = None, *, kind: Optional[str] = None) -> ArtifactHandle:
        """Register a file the kernel wrote (relative to its working directory) as a new artifact."""
        data = self.client.get_file(path)
        return self.artifacts.put_file(data, name or path.rsplit('/', 1)[-1].lower(), kind=kind or kind_from_filename(path))

    def close(self) -> None:
        kernel, self.kernel_id = self.kernel_id, None
        if kernel is not None:
            try:
                self.client.shutdown(kernel)
            except Exception:  # teardown must never mask the run's own outcome
                pass


class SandboxManager:
    """Hands out sandboxes for a runtime, at most ``max_active`` at a time per runtime in this process."""

    _limits: Dict[str, threading.BoundedSemaphore] = {}
    _limits_lock = threading.Lock()

    def __init__(self, store: Any = None, *, runtime: str = 'local', notebooks: Any = None, clients: Optional[Callable[[str], Any]] = None,
                 max_active: int = 2, wait_seconds: float = 300.0, cell_timeout: float = 1800.0) -> None:
        self.store = store
        self.runtime = runtime
        self._notebooks = notebooks
        self._clients = clients
        self.max_active = max_active
        self.wait_seconds = wait_seconds
        self.cell_timeout = cell_timeout

    def _semaphore(self) -> threading.BoundedSemaphore:
        key = f'{self.runtime}:{self.max_active}'
        with self._limits_lock:
            return self._limits.setdefault(key, threading.BoundedSemaphore(self.max_active))

    def _client(self) -> Any:
        if self._clients is not None:
            return self._clients(self.runtime)
        notebooks = self._notebooks
        if notebooks is None:
            from quanterm.notebook.service import NotebookService
            notebooks = NotebookService(self.store)
        try:
            return notebooks.client_for(self.runtime)
        except KeyError as exc:
            raise SandboxError(f'notebook runtime {self.runtime!r} is not one of yours; add it under Research › ML model › Notebook') from exc

    @contextmanager
    def session(self, run_id: str, artifacts: ArtifactStore) -> Iterator[Sandbox]:
        """A sandbox for the block; its kernel is always shut down afterwards."""
        semaphore = self._semaphore()
        if not semaphore.acquire(timeout=self.wait_seconds):
            raise SandboxError(f'all {self.max_active} sandboxes on runtime {self.runtime!r} are busy; retry later')
        sandbox: Optional[Sandbox] = None
        try:
            client = self._client()
            client.folder = f"{client.folder}/autoquant/{run_id}".strip('/')
            sandbox = Sandbox(client, run_id, artifacts, cell_timeout=self.cell_timeout)
            yield sandbox
        finally:
            if sandbox is not None:
                sandbox.close()
            semaphore.release()
