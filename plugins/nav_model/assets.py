"""Fixed, plugin-owned assets. Never download or alter the host interpreter."""
import hashlib
import json
import os
from pathlib import Path
import sys

VERSION = json.loads((Path(__file__).with_name('plugin.json')).read_text())['version']
RUNTIME_COMMIT = 'd3f09c9bbd542fbfbe68c8569a1173550c408969'
ARCHIVE_SHA = 'bcb4dbf8538879a7d3f2dc1968bca2b9c63ac2cc81489c54640a05564149464f'
MODEL_SHA = '1d18c42ea4cd95c8bffab4635844b78b8e2d4e25b9de44a9c5ac2e0961371a2e'
FILES = {
  'big_driving_tinygrad.pkl': '52205044e136efb64a6a841c9b016cf35b1db81186dd0f941b62eee5ebdcde24',
  'big_driving_warp_1344x760_tinygrad.pkl': '7c8ef467be695bbef811b23a7771addecf30c41023739bccb457ea1bf8faca47',
  'big_driving_warp_1928x1208_tinygrad.pkl': '2b7a21c6e787d962a15c10488c3b039e3888ae282bb11bacca7b9982a86a66cf',
}


def directory():
  from openpilot.tesla.manifest import INSTALL_DIR
  return INSTALL_DIR / '.data' / 'nav_model'


def digest(path):
  with path.open('rb') as stream:
    return hashlib.file_digest(stream, 'sha256').hexdigest()


def verify():
  root = directory()
  expected = json.loads((Path(__file__).parent / 'runtime_files.json').read_text())
  expected.update({f'models/{name}': sha for name, sha in FILES.items()})
  for relative, sha in expected.items():
    path = root / relative
    if path.is_symlink() or not path.is_file() or digest(path) != sha:
      raise ValueError(f'nav_model asset missing or changed: {relative}')
  # Extra importable source must not shadow a reviewed runtime module.
  engine = root / 'runtime' / 'tinygrad_repo'
  for path in engine.rglob('*.py'):
    if path.relative_to(root).as_posix() not in expected:
      raise ValueError('unexpected runtime source')
  return root


def activate_runtime():
  if any(name == 'tinygrad' or name.startswith('tinygrad.') for name in sys.modules):
    raise RuntimeError('pinned runtime requires a fresh process')
  root = directory() / 'runtime'
  sys.path[:0] = [str(root), str(root / 'tinygrad_repo')]
  os.environ.update(DEV='USB+AMD:LLVM', GMMU='0', AM_POWER_LIMIT='100')
