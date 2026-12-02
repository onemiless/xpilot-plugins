"""Offline developer provisioning/rebuild; never executed by the plugin.

Provision exact reviewed artifacts with --runtime --model --warps.
--compile-onnx additionally rebuilds model and warps using the pinned source;
review and update artifact hashes in a new plugin version if serialization changes.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

from assets import ARCHIVE_SHA, FILES, MODEL_SHA, directory, digest


def provision(args):
  if digest(args.runtime) != ARCHIVE_SHA:
    raise ValueError('wrong tinygrad source archive')
  destination = directory()
  if destination.exists():
    raise ValueError('asset directory already exists; preserve it before provisioning a new version')
  destination.parent.mkdir(parents=True, exist_ok=True)
  with tempfile.TemporaryDirectory(prefix='nav-model-build-', dir=destination.parent) as temp:
    stage = Path(temp) / 'nav_model'
    engine = stage / 'runtime' / 'tinygrad_repo'
    engine.mkdir(parents=True)
    with tarfile.open(args.runtime) as archive:
      for member in archive:
        parts = Path(member.name).parts[1:]
        if not parts:
          continue
        if member.issym() or member.islnk() or '..' in parts or Path(*parts).is_absolute():
          raise ValueError('unexpected source archive entry')
        target = engine.joinpath(*parts)
        if member.isdir():
          target.mkdir(parents=True, exist_ok=True)
        elif member.isfile():
          target.parent.mkdir(parents=True, exist_ok=True)
          with archive.extractfile(member) as src, target.open('wb') as dst:
            shutil.copyfileobj(src, dst)
        else:
          raise ValueError('nonregular source archive entry')
    models = stage / 'models'
    models.mkdir()
    if args.compile_onnx:
      compile_assets(args.compile_onnx, engine, models)
    else:
      sources = {'big_driving_tinygrad.pkl': args.model}
      sources.update({name: args.warps / name for name in FILES if 'warp' in name})
      for name, path in sources.items():
        if digest(path) != FILES[name]:
          raise ValueError(f'wrong asset {name}')
        shutil.copyfile(path, models / name)
    for name, sha in FILES.items():
      if digest(models / name) != sha:
        raise ValueError(f'rebuilt {name} differs: review a new asset lock/version before installing')
    expected = json.loads((Path(__file__).parent / 'runtime_files.json').read_text())
    for name, sha in expected.items():
      if digest(stage / name) != sha:
        raise ValueError(f'runtime source mismatch: {name}')
    os.replace(stage, destination)


def compile_assets(onnx, engine, models):
  from openpilot.common.params import Params
  from openpilot.system.camerad.cameras.nv12_info import get_nv12_info
  if not Params().get_bool('IsOffroad') or Params().get_bool('IsEngaged'):
    raise ValueError('park before rebuilding')
  if digest(onnx) != MODEL_SHA:
    raise ValueError('wrong ONNX')
  env = dict(os.environ, PYTHONPATH=str(engine), DEV='USB+AMD:LLVM', AM_POWER_LIMIT='100', GMMU='0')
  scripts = engine / 'examples' / 'openpilot'
  subprocess.run([sys.executable, str(scripts / 'compile_onnx.py'), str(onnx.resolve()),
                  str(models / 'big_driving_tinygrad.pkl'), '--out-of-band', '--retargetable',
                  '--benchmark-runs', '3'], cwd=models, env=env, check=True, timeout=900)
  for width, height in ((1344, 760), (1928, 1208)):
    stride, y_height, uv_height, _ = get_nv12_info(width, height)
    frame = f'{width},{height},{stride},{y_height},{uv_height},{stride*(y_height+uv_height)}'
    subprocess.run([sys.executable, str(scripts / 'compile_warp.py'), '--frame', frame,
                    '--warp-to', '512x256', '--layout', 'yuv420', '--frames', '2', '--retargetable',
                    '--benchmark-runs', '3', '--output', str(models / f'big_driving_warp_{width}x{height}_tinygrad.pkl')],
                   cwd=models, env=env, check=True, timeout=600)


if __name__ == '__main__':
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument('--runtime', type=Path, required=True)
  parser.add_argument('--model', type=Path)
  parser.add_argument('--warps', type=Path)
  parser.add_argument('--compile-onnx', type=Path)
  args = parser.parse_args()
  if not args.compile_onnx and (args.model is None or args.warps is None):
    parser.error('provide --model and --warps, or --compile-onnx')
  provision(args)
