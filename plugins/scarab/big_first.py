"""Run the selected SP big model in this manager process, or replace it with the isolated local runner."""
import errno
import os
from pathlib import Path
import sys


def run_big():
  from openpilot.common.hardware.usb import cable_connected
  from openpilot.selfdrive.modeld.helpers import chestnut_compiled, chestnut_present
  if not (chestnut_present() or cable_connected()):
    return

  from openpilot.common.hardware.hw import Paths
  from openpilot.sunnypilot.models.helpers import get_active_bundle
  bundle = get_active_bundle(chestnut=True)
  if bundle is not None:
    if not bundle.models or not (Path(Paths.model_root()) / bundle.models[0].artifact.fileName).is_file():
      return
    from openpilot.sunnypilot.modeld_v2 import modeld
  elif chestnut_compiled():
    from openpilot.selfdrive.modeld import modeld
  else:
    return
  modeld.main(require_big=True)


def main():
  # SP's development override applies to both slots and can silently replace the selected model.
  os.environ.pop("COMBINED_MODEL_PKL", None)
  env = os.environ.copy()
  from openpilot.common.params import Params
  from openpilot.common.swaglog import cloudlog
  try:
    run_big()
  except Exception:
    cloudlog.exception("Big model unavailable, starting local model")

  # exec discards the interpreter and any timed-out loader thread, but inherits the environment and native fds.
  params = Params()
  params.put_bool("ChestnutLoading", False, block=True)
  params.put_bool("ChestnutActive", False, block=True)
  for key in os.environ.keys() - env.keys():
    del os.environ[key]
  os.environ.update(env)
  for entry in os.listdir("/proc/self/fd"):
    fd = int(entry)
    if fd > 2:
      try:
        os.set_inheritable(fd, False)
      except OSError as exc:
        if exc.errno != errno.EBADF:  # already closed (including the directory fd)
          raise
  os.execv(sys.executable, [sys.executable, "-B", str(Path(__file__).with_name("runner.py"))])


if __name__ == "__main__":
  main()
