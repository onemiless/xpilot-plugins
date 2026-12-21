"""First complete CPU-side fault evidence, without reading a failed GPU.

A small failure record survives interruption of the larger frame snapshot.
Incomplete captures can be retried; the first complete capture is preserved.
"""
import hashlib
import json
import os
import time
import zipfile

import numpy as np

from .assets import directory


def complete(summary, snapshot):
  if not summary.is_file() or not snapshot.is_file() or not zipfile.is_zipfile(snapshot):
    return False
  try:
    report = json.loads(summary.read_text())
  except (ValueError, OSError):
    return False
  expected = report.get('snapshot_sha256')
  if expected is None:  # Preserve complete snapshots from the original format.
    return True
  with snapshot.open('rb') as stream:
    return hashlib.file_digest(stream, 'sha256').hexdigest() == expected


_rotated = False


def rotate(root):
  """Keep the previous complete capture under a timestamp so the next run records its own inputs."""
  global _rotated
  if _rotated:
    return
  _rotated = True
  summary, snapshot = root / 'summary.json', root / 'inputs-and-state.npz'
  if complete(summary, snapshot):
    stamp = time.strftime('%Y%m%d-%H%M%S', time.gmtime(summary.stat().st_mtime))
    try:
      os.replace(root, root.with_name(f'first-nonfinite-{stamp}'))
    except OSError:
      pass


def capture(model, output, inputs):
  root = directory() / 'first-nonfinite'
  rotate(root)
  root.mkdir(mode=0o700, exist_ok=True)
  snapshot = root / 'inputs-and-state.npz'
  summary = root / 'summary.json'
  if complete(summary, snapshot):
    return
  if summary.exists():
    previous = root / 'incomplete-summary.json'
    if not previous.exists():
      os.replace(summary, previous)
    else:
      summary.unlink()
  arrays = {f'host_{k}': v.copy() for k, v in model.npy.items()}
  arrays['packed_input'] = model.packed_input.copy()
  arrays['output'] = output.copy()
  statistics = {name: {'shape': list(v.shape), 'dtype': str(v.dtype),
                       'nonfinite': int(np.count_nonzero(~np.isfinite(v)))} for name,v in arrays.items()}
  report = {'capture_format': 2, 'pid': os.getpid(), 'monotonic_ns': time.monotonic_ns(), 'arrays': statistics,
            'nav_reset': bool(inputs.get('nav_reset')), 'navigation_present': model.navigation_present,
            'gpu_state_read': False, 'state_names': list(model.state_pairs),
            'state_phase': 'not collected: GPU reads after a failure can stall fallback'}
  report['small_inputs'] = {name: np.where(np.isfinite(value), value, None).tolist()
                           for name, value in model.npy.items() if value.size <= 128}
  bad = np.flatnonzero(~np.isfinite(output))[:16]
  report['output_nonfinite_indices'] = bad.tolist()
  # No GPU access here: output and packed_input are already CPU-owned arrays.
  # Save this small record before larger camera data, in case the process stops.
  failure = root / 'failure.json'
  if not failure.exists():
    temporary = failure.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(report, indent=2, allow_nan=False))
    os.replace(temporary, failure)
  snapshot_tmp = root / 'inputs-and-state.npz.tmp'
  summary_tmp = root / 'summary.json.tmp'
  try:
    with snapshot_tmp.open('wb') as stream:
      np.savez(stream, **arrays)
    os.replace(snapshot_tmp, snapshot)
    with snapshot.open('rb') as stream:
      report['snapshot_sha256'] = hashlib.file_digest(stream, 'sha256').hexdigest()
    summary_tmp.write_text(json.dumps(report, indent=2, allow_nan=False))
    os.replace(summary_tmp, summary)  # Commit marker only after the snapshot exists.
  finally:
    snapshot_tmp.unlink(missing_ok=True)
    summary_tmp.unlink(missing_ok=True)
