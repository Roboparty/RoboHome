"""Reuse only CUDA's content-keyed compiled kernels, never scene evidence."""
from pathlib import Path
import tempfile
import warnings


def cache_directory(config, output):
    private = Path(output)/'runtime_tmp/cuda_cache'
    policy = config.get('cuda_cache_policy', 'per_job')
    if policy == 'per_job':
        private.mkdir(parents=True, exist_ok=True)
        return private
    if policy != 'reuse':
        raise ValueError('Invalid CUDA cache policy')
    root = Path(config.get('cuda_kernel_cache_root') or Path.home()/'.cache/rhg/cuda_kernels')
    try:
        root.mkdir(parents=True, exist_ok=True)
        # A cache is optional for correctness. Preserve the original execution
        # path if a read-only/full cache cannot accept a driver write.
        with tempfile.TemporaryFile(dir=root):
            pass
        return root
    except OSError as exc:
        warnings.warn(f'CUDA kernel cache unavailable; using job-private cache: {exc}', RuntimeWarning)
        private.mkdir(parents=True, exist_ok=True)
        return private


def cache_evidence(config, directory):
    root = Path(directory)
    try:
        entries = sum(1 for p in root.rglob('*') if p.is_file())
    except OSError as exc:
        warnings.warn(f'CUDA cache inventory unavailable: {exc}', RuntimeWarning)
        entries = None
    return {'policy':config.get('cuda_cache_policy','per_job'), 'path':str(root),
            'scope':'CUDA driver compiled kernels only; no scene, material, or acceptance reuse',
            'cache_key_authority':'CUDA driver hashes kernel code and invalidates on driver upgrades',
            'entries_before_execution':entries}
