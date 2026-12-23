"""Managed child process: pinned runtime never enters manager/UI processes."""
import json
import os
import signal
import sys
import threading
import time
import traceback
import faulthandler

from .assets import VERSION, activate_runtime, directory, verify


def report(stop):
  root = directory()
  while not stop.is_set():
    path = root / 'status.tmp'
    updated_at = time.time()  # noqa: TID251 - existing store status contract uses epoch time.
    path.write_text(json.dumps({'state': 'Local ready', 'version': VERSION, 'updated_at': updated_at}))
    os.replace(path, root / 'status.json')
    stop.wait(1)


def main():
  stop = threading.Event()
  reporter = threading.Thread(target=report, args=(stop,), daemon=True)
  failed = False
  diagnostic_file = None
  diagnostic_armed = False
  def terminate(signum, frame):
    raise SystemExit(0)
  signal.signal(signal.SIGTERM, terminate)
  try:
    try:
      diagnostic_file = (directory() / 'startup-stack-diagnostic.log').open('a', buffering=1)
      diagnostic_file.write('NAV_STARTUP_DIAG pid=%d wall=%.3f\n' % (os.getpid(), time.time()))
      faulthandler.dump_traceback_later(40, file=diagnostic_file)
      diagnostic_armed = True
    except (OSError, RuntimeError, ValueError):
      if diagnostic_file is not None:
        diagnostic_file.close()
        diagnostic_file = None
    verify()
    activate_runtime()
    from .loop import main as run

    # Start readiness reporting only after the first successful model frame.
    def ready():
      if diagnostic_armed:
        faulthandler.cancel_dump_traceback_later()
      reporter.start()
    run(ready=ready)
  except Exception:
    traceback.print_exc()
    failed = True
  finally:
    if diagnostic_armed:
      faulthandler.cancel_dump_traceback_later()
    if diagnostic_file is not None:
      diagnostic_file.close()
    stop.set()
    if reporter.ident is not None:
      reporter.join(.2 if failed else 2)
    try:
      (directory() / 'status.json').unlink(missing_ok=True)
    except OSError:
      traceback.print_exc()
    if failed:
      # The manager owns teardown/replacement. Fatal GPU paths must not enter
      # tinygrad's USB atexit finalizers and delay release to the local model.
      sys.stderr.flush()
      os._exit(1)


if __name__ == '__main__':
  main()
